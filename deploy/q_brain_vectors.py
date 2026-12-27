"""Loopback MiniLM embeddings for approved text inside Q's offline container."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
from threading import Lock, Thread

DIMENSIONS = 384
MAX_BODY = 4 * 1024 * 1024
_encoder = None


def _texts(value):
    texts = [value] if isinstance(value, str) else value
    if not isinstance(texts, list) or not 1 <= len(texts) <= 2048:
        raise ValueError("Invalid embedding batch")
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Invalid embedding input")
        text.encode("utf-8")  # Reject unpaired JSON surrogates before native tokenization.
    return texts


def _load(folder):
    path = Path(folder).resolve()
    sys.path.insert(0, str(path / "lib"))
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    finally:
        sys.path.pop(0)

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    model = ort.InferenceSession(str(path / "model.onnx"), opts, providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=112)
    tokenizer.enable_padding()
    lock = Lock()

    def embed(texts):
        # Match recall.encode_server without retaining a cache of private inputs.
        vectors = []
        tokens = 0
        with lock:
            for offset in range(0, len(texts), 12):
                batch = tokenizer.encode_batch(texts[offset:offset + 12])
                inputs = {
                    name: np.array([getattr(item, attr) for item in batch], dtype=np.int64)
                    for name, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                       ("token_type_ids", "type_ids"))
                }
                mask = inputs["attention_mask"]
                tokens += int(mask.sum())
                hidden = model.run(None, inputs)[0]
                if hidden.shape != (*mask.shape, DIMENSIONS):
                    raise RuntimeError("Unexpected MiniLM output shape")
                pooled = (hidden * mask[:, :, None]).sum(axis=1)
                pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
                if not np.isfinite(pooled).all():
                    raise RuntimeError("Invalid MiniLM output")
                vectors.extend(pooled.astype("<f4"))
        return vectors, tokens

    return embed


def encode(texts):
    """Return one list of 384 floats per input, in order, after start()."""
    if _encoder is None:
        raise RuntimeError("Start the local embedding server first")
    vectors, _ = _encoder(_texts(texts))
    return [v.tolist() for v in vectors]


class _Request(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass  # Never log request lines, headers or inputs.

    def reply(self, status, payload):
        body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self.reply(code, {"error": {"message": "Embedding failed" if code >= 500 else "Invalid request",
                                    "type": "server_error" if code >= 500 else "invalid_request_error"}})

    def do_GET(self):
        if self.path not in ("/health", "/v1/health"):
            return self.send_error(404)
        self.reply(200, {"status": "ok", "dimensions": DIMENSIONS})

    def do_POST(self):
        if self.path != "/v1/embeddings":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > MAX_BODY:
                return self.send_error(413)
            if size <= 0 or "Transfer-Encoding" in self.headers:
                return self.send_error(400)
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self.send_error(400)
            req = json.loads(raw.decode("utf-8"))
            texts = _texts(req["input"])
            fmt = req.get("encoding_format", "float")
            model = req.get("model", "all-MiniLM-L6-v2")
            if (fmt not in ("float", "base64") or req.get("dimensions", DIMENSIONS) != DIMENSIONS
                    or not isinstance(model, str)):
                return self.send_error(400)
        except (ValueError, KeyError, TypeError, RecursionError):
            return self.send_error(400)

        try:
            vectors, tokens = self.server.embed(texts)
        except Exception:
            return self.send_error(500)
        data = []
        for i, vector in enumerate(vectors):
            value = base64.b64encode(vector.tobytes()).decode("ascii") if fmt == "base64" else vector.tolist()
            data.append({"object": "embedding", "index": i, "embedding": value})
        self.reply(200, {"object": "list", "model": model, "data": data,
                         "usage": {"prompt_tokens": tokens, "total_tokens": tokens}})


class _Server(HTTPServer):
    def handle_error(self, request, client_address):
        pass  # Suppress traceback output on broken connections.


def start(folder):
    """Load the bundled encoder synchronously, then serve until server.shutdown()."""
    global _encoder
    embed = _load(folder)
    server = _Server(("127.0.0.1", 18087), _Request)
    server.embed = embed
    try:
        Thread(target=server.serve_forever, name="q-brain-vectors", daemon=True).start()
    except Exception:
        server.server_close()
        raise
    _encoder = embed
    return server
