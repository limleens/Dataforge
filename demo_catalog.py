"""Create one small synthetic run against the local API, then search and publish."""

import io
import json
import os
import time
import urllib.request
import uuid
from PIL import Image
from dotenv import load_dotenv

load_dotenv()


def request(path, method="GET", body=None, headers=None):
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path, method=method, data=body, headers=headers or {}
    )
    if os.getenv("DF_EDITOR_KEY"):
        req.add_header("X-API-Key", os.environ["DF_EDITOR_KEY"])
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main():
    boundary = uuid.uuid4().hex
    payload = bytearray()

    def field(name, content):
        payload.extend(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        payload.extend(content + b"\r\n")

    field("dataset_name", b"Palette")
    for name, color in [("a.png", "red"), ("b.png", "blue"), ("c.png", "#f50202")]:
        buf = io.BytesIO()
        Image.new("RGB", (96, 96), color).save(buf, "PNG")
        field(f'files"; filename="{name}', buf.getvalue())
    payload.extend(f"--{boundary}--\r\n".encode())
    run = request(
        "/datasets/upload",
        "POST",
        bytes(payload),
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )["run_id"]
    path = f"/runs/{run}"
    print("Published", request(path + "/publish", "POST")["version"])
    print(request(path + "/index", "POST"))
    image = next(i["id"] for i in request(path + "/images") if i["filename"] == "a.png")
    for _ in range(90):
        time.sleep(1)
        try:
            result = request(path + f"/similar/{image}?k=2")
            if len(result["matches"]) == 2:
                print(json.dumps(result, indent=2))
                return
        except urllib.error.HTTPError as ex:
            if ex.code != 404:
                raise
    raise TimeoutError("Check worker logs and model configuration")


if __name__ == "__main__":
    main()
