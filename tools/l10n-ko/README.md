# Korean translation helpers

Scripts for filling in the Korean `.po` files of the forked Lomiri projects.
The translations themselves are in the projects' `po/ko.po`.

- `ko-clone.sh` clones the forks into `~/ko-work` and prints the state of
  each one's `ko.po`.
- Templates: `ko-genpot.sh` (lomiri-system-settings) and `ko-fullpot.sh` (any
  package) make a template from every source file, not only those in
  `POTFILES.in`, and list the strings `ko.po` leaves without Korean;
  `ko-extras-pot.sh` makes the template of the lomiri-system-settings-extras
  domain. `ko-buildpot.sh` and `ko-buildsim.sh` do what a build does with a
  po (a template from `POTFILES.in`, then msgmerge) and report the
  translations it drops or turns fuzzy; `ko-builddiff.sh` compares a po with
  its build-merged copy.
- Lists: `ko-dump.py` prints a po's entries without Korean, `ko-pairs.py`
  every msgid with its msgstr for review. `ko-todo.json` is a list of
  strings to translate (msgid, context, plural).
- Translation tables: `ko-apply.py` applies a `ko-t-*.py` table (`T`, `NEW`,
  `DROP`) to a po, `ko-apply-lss.py` its own table to lomiri-system-settings'
  po, and `po_add.py` adds a `ko_*.py` list (`ENTRIES`). `ko-lib.py` is the
  `.po` reader and writer of `ko-apply*.py` and `ko-dump.py`; it keeps
  untouched entries byte for byte.
- `ko-lss-changelog.txt` is the `debian/changelog` entry of
  lomiri-system-settings' translation.
- `ko-commit.sh` commits named paths with a message file and runs
  `ko-scan.sh`, which lists a fork's commits on top of upstream, their
  authors, and personal paths, keys or device identifiers in them.
  `ko-final.sh` checks that each fork's remote branch equals the local one
  and that its `ko.po` passes `msgfmt -c`.
