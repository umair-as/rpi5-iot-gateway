---
paths:
  - "meta-iot-gateway/**"
  - "kas/**"
  - "scripts/**"
  - "Makefile"
---

# Comment style

For recipes, classes, kas files and scripts. The reader is a maintainer months
later. Existing files predate these rules: apply them to the lines a change
touches. A comment inside a task function can change its signature and cause a
rebuild, so clean up comments only together with a planned build.

## Rule

A comment states a fact the code does not show: a constraint, a workaround, two
places that must stay in sync, or a trap. If a maintainer would not miss it, leave
it out.

- At most about four lines. Longer reasoning goes in `docs/`, and the comment
  links to it.
- State what is, not what the reader should do or what happened while it was
  written.
- No "we", "our" or "I", no dates or board observations, no em dashes.
- Do not describe what was removed or how it used to work. Git has that.
- `DESCRIPTION` says what the package is, in at most three lines.

```
# Wrong
# We noticed on the bench that getent is missing, so this now uses grep instead
# of the old check, which stopped the service on the first prod boot.

# Right
# getent is not installed: glibc ships it in a separate package.
```
