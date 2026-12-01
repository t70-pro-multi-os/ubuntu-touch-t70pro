# Korean translation helpers (November 2026)

Scripts the November 29 session used to fill in the Korean `.po` files of the
forked Lomiri projects: clone the forks (`ko-clone.sh`), generate and scan
templates (`ko-genpot.sh`, `ko-fullpot.sh`, `ko-extras-pot.sh`, `ko-scan.sh`),
apply the translation tables (`ko-t-*.py`, `ko-apply*.py`, `ko_*.py`,
`po_add.py`, with the `.po` reader/writer `ko-lib.py`), build and compare
(`ko-build*.sh`), and commit (`ko-commit.sh`). `ko-todo.json` is the list of
strings that were still open. The translations themselves are in the
projects' `po/ko.po`.
