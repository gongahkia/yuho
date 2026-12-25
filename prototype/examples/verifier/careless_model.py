"""A stand-in for a model, to show the `--run` protocol and a repair without a provider.

usage: yuho read examples/verifier/stall.txt --proposer command \
           --run "python examples/verifier/careless_model.py" --output NEW_DIR

A real wrapper does the same three things: read the request from stdin, ask its model
for JSON that fits `schema`, and write that JSON to stdout.
"""

import json
import sys
from pathlib import Path

request = json.load(sys.stdin)  # instructions, input and schema, all strings or JSON
refused = "refused" in json.loads(request["input"])  # set once a draft has been refused
# The first draft drops "until the contrary is shown". The second one keeps it.
draft = "stall.faithful.json" if refused else "stall.rebuttal-dropped.json"
sys.stdout.write((Path(__file__).parent / draft).read_text(encoding="utf-8"))
