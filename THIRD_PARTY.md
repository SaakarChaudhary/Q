# Third-party software and services

Q is an independent extension. It does not include the Hermes Agent source, a model, the Telegram Web App SDK or prebuilt containers. The project license covers the contributors' code. Each dependency retains its own license.

| Component | Scope | Upstream |
|---|---|---|
| Hermes Agent | Host runtime and plugin hooks | [Source and license](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE) |
| Python and SQLite | Runtime and ledger | [Python](https://www.python.org/), [SQLite](https://sqlite.org/) |
| PyYAML | Installer configuration | [PyYAML](https://pypi.org/project/PyYAML/) |
| cryptography | Optional session encryption | [cryptography](https://pypi.org/project/cryptography/) |
| Playwright and browser binaries | Optional browser image | [Playwright](https://github.com/microsoft/playwright), [Dockerfile](hermes/plugins/jarvis-work/Browser.Dockerfile) |
| Document libraries | Optional office exports | [Pinned dependency list](hermes/plugins/jarvis-work/office-requirements.txt) |

Telegram, Composio, Google and model providers are external services. Their accounts, fees and terms are separate. Names of third-party platforms in adapters indicate compatibility targets and do not imply endorsement.

Optional local semantic search uses [ONNX Runtime](https://github.com/microsoft/onnxruntime), [Hugging Face Tokenizers](https://github.com/huggingface/tokenizers), [NumPy](https://numpy.org/) and [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2). Install these separately.

Optional Vault dependencies and their versions are listed in [package-lock.json](hermes/q-vault/package-lock.json). Vault verifies the Telegram Web App SDK against a pinned SHA-256 digest before bundling it locally. The optional VM builds Alpine Linux and runs QEMU. The Composio catalog contains toolkit and action identifiers only.
