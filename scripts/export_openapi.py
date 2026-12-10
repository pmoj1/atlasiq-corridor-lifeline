"""Export/check the actual typed API contract without source or model requests."""
import argparse
import json
from pathlib import Path
import tempfile
from corridor_lifeline.api_v1 import create_app
from corridor_lifeline.mining_server import MiningService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / 'docs/api/openapi.json'
    with tempfile.TemporaryDirectory() as directory:
        service = MiningService(directory)
        try:
            content = json.dumps(create_app(service).openapi(), indent=2, sort_keys=True) + '\n'
        finally:
            service.close()
    if args.check:
        if not target.is_file() or target.read_text() != content:
            parser.exit(1, 'API contract drift: run make contracts and review the generated change.\n')
        print('Typed API contract matches the implementation')
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        print('Wrote ' + str(target))


if __name__ == '__main__':
    main()
