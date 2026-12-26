"""Make local development credentials without overwriting any existing .env."""
from pathlib import Path
from secrets import token_hex

if __name__ == "__main__":
    contents = Path(".env.example").read_text().splitlines()
    generated = {"POSTGRES_PASSWORD", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"}
    with Path(".env").open("x", encoding="utf8") as output:
        for line in contents:
            key = line.split("=", 1)[0]
            print(f"{key}={token_hex(16)}" if key in generated else line, file=output)
        for role in ("READER", "EDITOR"):
            print(f"DF_{role}_KEY={token_hex(32)}", file=output)
