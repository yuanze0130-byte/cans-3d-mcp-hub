"""Publish a verified pair of Max Skills release archives to the static site."""
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path


def build(source, target):
    sums = dict(line.split()[::-1] for line in (source / "SHA256SUMS.txt").read_text().splitlines() if line.strip())
    packages = []
    for edition in ("full", "lite"):
        path, = source.glob(f"cans-3dsmax-skills-*-{edition}.zip")
        version = re.fullmatch(r"cans-3dsmax-skills-(\d+\.\d+\.\d+)-\w+.zip",path.name)[1]
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != sums[path.name]:
            raise ValueError(path.name)
        with zipfile.ZipFile(path) as z:
            if z.testzip() or not {"LICENSE","NOTICE.md"} <= set(z.namelist()):
                raise ValueError("Invalid archive")
            topics = []
            for file in sorted(z.namelist()):
                if re.fullmatch(r"skills/[^/]+/SKILL.md",file):
                    heading = re.search(r"^# (.+)$",z.read(file).decode(),re.M)[1]
                    topics.append(heading.split("·")[-1].strip())
        packages.append(dict(file=path.name, name="Cans 3ds Max Skills", edition=edition,
                             version=version, topics=topics, size=len(data), sha256=digest))
    if packages[0]["version"] != packages[1]["version"] or not set(packages[1]["topics"]) <= set(packages[0]["topics"]):
        raise ValueError("Inconsistent editions")
    target.mkdir(parents=True,exist_ok=True)
    for item in packages:
        dest = target / item["file"]
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()!=item["sha256"]:
            raise ValueError("Version already published with different bytes")
        if not dest.exists():
            dest.write_bytes((source / dest.name).read_bytes())
    (target / "catalog.json").write_text(json.dumps(packages,ensure_ascii=False,indent=2),encoding="utf-8")


if __name__=="__main__":
    build(Path(sys.argv[1]),Path(__file__).parent / "ui" / "skills")
