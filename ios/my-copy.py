#!/usr/bin/env python3
"""Makes a copy of the app that already knows where Sterling is, so nobody has to type it on the phone.
That copy is private. Keep it out of git (data/ is ignored).

  python3 ios/my-copy.py Sterling.ipa http://192.168.1.20:8000 ~/Downloads/Sterling.ipa"""
import plistlib
import sys
import zipfile

INFO = "Payload/Sterling.app/Info.plist"


def main(app: str, address: str, copy: str) -> None:
    with zipfile.ZipFile(app) as a, zipfile.ZipFile(copy, "w", zipfile.ZIP_DEFLATED) as b:
        for f in a.infolist():
            data = a.read(f)
            if f.filename == INFO:
                info = plistlib.loads(data)
                info["SterlingAddress"] = address
                data = plistlib.dumps(info, fmt=plistlib.FMT_BINARY)
            b.writestr(f, data)                      # f keeps each file's permissions, which the program itself needs
    with zipfile.ZipFile(copy) as b:
        print(f"{copy} opens {plistlib.loads(b.read(INFO))['SterlingAddress']}")


if __name__ == "__main__":
    if len(sys.argv) != 4 or not sys.argv[2].startswith(("http://", "https://")):
        sys.exit(__doc__)
    main(*sys.argv[1:])
