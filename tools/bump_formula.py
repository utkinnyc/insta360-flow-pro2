"""Point the Homebrew formula at a new PyPI release.

Reads PyPI's JSON for one release on stdin and rewrites the formula's own
url and sha256 (the first pair, two-space indented), leaving the dependency
resources alone.

    curl -s https://pypi.org/pypi/insta360-flow-pro2/0.1.1/json | python3 tools/bump_formula.py Formula/insta360-flow-pro2.rb
"""
import json
import re
import sys

sdist = next(u for u in json.load(sys.stdin)["urls"] if u["packagetype"] == "sdist")
path = sys.argv[1]
text = open(path).read()
text = re.sub(r'^  url ".*"$', f'  url "{sdist["url"]}"', text, count=1, flags=re.M)
text = re.sub(r'^  sha256 ".*"$', f'  sha256 "{sdist["digests"]["sha256"]}"', text, count=1, flags=re.M)
open(path, "w").write(text)
print(f"{path}: {sdist['filename']} {sdist['digests']['sha256']}")
