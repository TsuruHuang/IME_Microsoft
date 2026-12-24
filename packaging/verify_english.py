"""Rebuild the public English dictionary in memory and verify every entry."""
from pathlib import Path
import re
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "da1fbe602e38f26db846fa10120ee64c2b0324c0"
BASE = f"https://raw.githubusercontent.com/iDvel/rime-ice/{COMMIT}/en_dicts/"


def main():
    words = {}
    for name in ("en", "en_ext"):
        with urlopen(BASE + name + ".dict.yaml", timeout=45) as response:
            data = response.read().decode("utf-8-sig").replace("\r\n", "\n")
        for line in data.split("\n...\n", 1)[1].splitlines():
            word = line.split("\t", 1)[0]
            if re.fullmatch("[A-Za-z]{3,24}", word):
                words.setdefault(word.lower(), word)
    actual = (ROOT / "assets/english/english.tsv").read_text("utf-8").splitlines()
    if not words or actual != [f"{k}\t{words[k]}" for k in sorted(words)]:
        raise SystemExit("English vocabulary differs from the public sources")
    print(f"Verified {len(words)} entries from Rime Ice {COMMIT}")


if __name__ == "__main__":
    main()
