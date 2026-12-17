"""Optional, paid regression check. Run as python -m tests.evaluate."""

import os

from recall.learning import extract, generate, rank

if not os.getenv("OPENAI_API_KEY"):
    raise SystemExit("Live evaluation requires OPENAI_API_KEY")
text = "Mars has two moons. Phobos is the larger moon. Deimos is the smaller moon."
chunks = extract(text.encode(), False)
for question, expected in [
    ("Which moon is smaller?", "deimos"),
    ("Which moon is larger?", "phobos"),
    ("What is the atmospheric pressure on Mars?", None),
]:
    result, trace = generate(rank(chunks, question), question)
    print(question, trace)
    assert trace["provider"] == "openai"
    if expected:
        assert expected in result["answer"].lower() and result["quote"] in text
    else:
        assert result["page"] is None
