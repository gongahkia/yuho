SHELL := bash
.SHELLFLAGS := -euo pipefail -c

UV ?= uv
UV_FLAGS ?=

.PHONY: test verify

test:
	env -u OPENAI_API_KEY -u YUHO_ENABLE_LIVE $(UV) run --project prototype $(UV_FLAGS) --locked --extra openai --extra lsp --extra mcp --python 3.12 python -m pytest -q prototype/tests

verify:
	$(UV) lock --project prototype $(UV_FLAGS) --check
	$(MAKE) test
