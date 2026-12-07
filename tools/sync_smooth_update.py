"""Copy tools/smooth_update_block.py into every app (between its begin/end markers).

Run from anywhere:  python tools/sync_smooth_update.py
First time only, an app without the markers gets the block inserted just before the anchor line below."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEGIN = "# ==== FoxDen smooth updates: begin"
END = "# ==== FoxDen smooth updates: end"
TARGETS = {
    "switcher.pyw": "class SettingsPage(ctk.CTkFrame):",
    "clipper/foxden_clipper_beta.pyw": "class ClipperSettingsPage(ctk.CTkFrame):",
    "launcher/foxden_launcher.pyw": "# ================================================================ window ====",
}


def main():
    block = open(os.path.join(ROOT, "tools", "smooth_update_block.py"), encoding="utf-8").read().strip("\n") + "\n"
    for rel, anchor in TARGETS.items():
        path = os.path.join(ROOT, rel)
        text = open(path, encoding="utf-8").read()
        if BEGIN in text:
            start = text.index(BEGIN)
            end = text.index("\n", text.index(END)) + 1
            new = text[:start] + block + text[end:]
        else:
            i = text.index(anchor)
            new = text[:i] + block + "\n\n" + text[i:]
        if new != text:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(new)
            print("updated", rel)
        else:
            print("unchanged", rel)


if __name__ == "__main__":
    sys.exit(main())
