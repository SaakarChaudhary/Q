"""Synthetic MiniLM and loopback checks. No model files or external network."""
from array import array
import base64
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

script = Path(__file__).resolve().parents[1] / "deploy/q_brain_vectors.py"
spec = importlib.util.spec_from_file_location("vectors", script)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


def synthetic(texts):
    if "synthetic-error" in texts:
        raise RuntimeError("synthetic-error")
    return [array("f", [float(len(t))] + [0.] * 383) for t in texts], len(texts)


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(setattr, app, "_encoder", app._encoder)
        with patch.object(app, "_load", return_value=synthetic) as load:
            cls.server = app.start("synthetic")
            load.assert_called_once_with("synthetic")
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, body=None, path="/v1/embeddings", status=200):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        try:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            conn.request("GET" if body is None else "POST", path, None if body is None else raw,
                         {"Content-Type": "application/json", "Authorization": "Bearer synthetic-marker"})
            response = conn.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, status)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return result
        finally:
            conn.close()

    def test_health_and_single(self):
        self.assertEqual(self.server.server_address, ("127.0.0.1", 18087))
        self.assertEqual(self.request(path="/health")["dimensions"], 384)
        result = self.request({"input": "tree", "model": "local"})
        self.assertEqual(result["model"], "local")
        self.assertEqual(result["object"], "list")
        self.assertEqual(result["data"], [{"object": "embedding", "index": 0,
                                          "embedding": [4.] + [0.] * 383}])

    def test_formats_and_direct_call(self):
        texts = ["red", "blue", "red"]
        expected = app.encode(texts)
        self.assertEqual([v[0] for v in expected], [3, 4, 3])
        for fmt in ("float", "base64"):
            result = self.request({"input": texts, "encoding_format": fmt, "dimensions": 384})
            self.assertEqual(result["usage"], {"prompt_tokens": 3, "total_tokens": 3})
            self.assertEqual([d["index"] for d in result["data"]], [0, 1, 2])
            for item, vector in zip(result["data"], expected):
                value = item["embedding"]
                if fmt == "base64":
                    value = list(struct.unpack("<384f", base64.b64decode(value, validate=True)))
                self.assertEqual(value, vector)

    def test_private_errors_and_recovery(self):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            for body in (b'{"synthetic-marker"', {}, [], {"input": []}, {"input": " "},
                         {"input": ["synthetic-marker", 1]}, {"input": "\ud800"},
                         {"input": "synthetic-marker", "dimensions": 512},
                         {"input": "synthetic-marker", "encoding_format": "bytes"}):
                result = self.request(body, status=400)
                self.assertNotIn("synthetic", json.dumps(result))
            self.request(path="/synthetic-marker", status=404)
            result = self.request({"input": "synthetic-error"}, status=500)
            self.assertNotIn("synthetic", json.dumps(result))
            with patch.object(app, "MAX_BODY", 8):
                self.request({"input": "synthetic-marker"}, status=413)
            self.request({"input": "recovered"})
        self.assertEqual(output.getvalue(), "")


class Encoder(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "Numeric checks require numpy")
    def test_local_model_mask_normalization_and_batches(self):
        import numpy as np

        tokenizer = Mock()
        tokenizer.encode_batch.side_effect = lambda texts: [
            SimpleNamespace(ids=[len(t), 4, 99], attention_mask=[1, 1, 0], type_ids=[0, 0, 0])
            for t in texts]

        def run(outputs, inputs):
            ids = inputs["input_ids"]
            self.assertEqual(ids.dtype, np.int64)
            self.assertTrue((inputs["token_type_ids"] == 0).all())
            hidden = np.zeros((*ids.shape, 384), dtype=np.float32)
            for col in range(3):
                hidden[:, col, col] = ids[:, col]
            return [hidden]

        ort = Mock()
        ort.InferenceSession.return_value.run.side_effect = run
        tokenizers = Mock()
        tokenizers.Tokenizer.from_file.return_value = tokenizer
        folder = script.parent / "synthetic"
        with patch.dict(sys.modules, onnxruntime=ort, tokenizers=tokenizers):
            embed = app._load(folder)
        ort.InferenceSession.assert_called_once_with(str(folder / "model.onnx"), ort.SessionOptions.return_value,
                                                     providers=["CPUExecutionProvider"])
        tokenizers.Tokenizer.from_file.assert_called_once_with(str(folder / "tokenizer.json"))
        tokenizer.enable_truncation.assert_called_once_with(max_length=112)
        tokenizer.enable_padding.assert_called_once_with()
        vectors, count = embed(["abc"] * 12 + ["xyz123"])
        self.assertEqual(count, 26)
        self.assertEqual([len(c.args[0]) for c in tokenizer.encode_batch.call_args_list], [12, 1])
        self.assertEqual(np.shape(vectors), (13, 384))
        self.assertEqual(vectors[0].tobytes(), struct.pack("<384f", .6, .8, *([0.] * 382)))
        np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1, rtol=1e-6)
        self.assertGreater(vectors[-1][0], vectors[0][0])


if __name__ == "__main__":
    unittest.main()
