"""Copies the held-out result table into the README: python -m evals.readme"""

from linewatch.config import ROOT

START, END = "<!-- eval table -->\n", "<!-- end of eval table -->"


def current_table() -> str:
    text = (ROOT / "README.md").read_text()
    return text.split(START)[1].split(END)[0].strip()


def report_table() -> str:
    return (ROOT / "evals" / "reports" / "heldout.md").read_text().strip()


if __name__ == "__main__":
    path = ROOT / "README.md"
    before, rest = path.read_text().split(START)
    path.write_text(before + START + report_table() + "\n" + END + rest.split(END)[1])
