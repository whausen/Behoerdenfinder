#!/usr/bin/env python3
"""Archive and verify a separately versioned GN250 ZIP."""
import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from audit_districts import write_json
from import_gn250 import CONFIG, archive_info
from import_addresses_osm import sha256


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--expected-sha256")
    a=parser.parse_args()
    config=json.loads(CONFIG.read_text())
    folder=a.output_dir
    folder.mkdir(parents=True,exist_ok=False)
    zipfile=folder/"gn250.utm32s.shape.zip"
    part=zipfile.with_suffix(".zip.part")
    subprocess.run(["curl","-fL","--retry","5","--output",str(part),config["source_url"]],check=True)
    digest=sha256(part)
    if a.expected_sha256 and digest!=a.expected_sha256.lower():
        raise ValueError("GN250 downloaded checksum mismatch")
    with ZipFile(part) as z:
        bad=z.testzip()
        if bad:
            raise ValueError("ZIP CRC invalid: "+bad)
    report=archive_info(part,digest,config)
    part.rename(zipfile)
    report.update(config,source_zip=str(zipfile),downloaded_at=datetime.now(timezone.utc).isoformat(),
                  status="download_verified",expected_sha256=a.expected_sha256)
    (folder/(zipfile.name+".sha256")).write_text(f"{digest}  {zipfile.name}\n")
    write_json(folder/"download-manifest.json",report)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
