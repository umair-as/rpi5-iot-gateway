---
paths:
  - "docs/**"
  - "README.md"
---

# Docs style

For `docs/` and `README.md`. The reader uses or evaluates the system as it is;
they did not follow the work that built it. Existing pages predate these rules:
apply them to the text a change touches, not to whole files.

## All docs

- Describe what exists, in the present tense. No build or debug history, no "not
  yet", "pending" or "will follow". A current limitation is a plain fact: "The
  desktop image is not hardened."
- Short sentences, common words, active voice. No em dashes: use a full stop,
  colon, comma or parentheses.
- Explain each thing in one place and link to it from elsewhere.
- No counts that change with every scan or build (CVE totals, package counts).
  Describe how to get the number.
- A measurement names its board, conditions and date.
- No `scratch/` paths, private project names, host names, `/home/<user>` paths or
  board addresses.
- No "we", "our" or "I". Instructions address the reader directly.

## README.md

The README is the front page. It says what the project is, which images exist,
how to start in three steps, and where the guides are.

- No script names, variable names, file paths inside the image, account details
  or troubleshooting. Those belong in a guide under `docs/`.
- One line per feature and per linked document.
- A new guide gets one line in the documentation list.
- Keep it under about 130 lines.
