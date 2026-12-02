# One-off helpers

Scripts that each make one change in another project's tree. Those changes
are in the projects' own history, and no build uses the scripts.

- `ais_follow.py <tree>` edits ayatana-indicator-sound
  (`src/volume-control-pulse.vala` and the GSettings schema): streams outside
  Ubuntu Touch's four roles follow the volume of one of them, and the
  `app-volumes` key holds each app's own volume.
- `ais_patch_header.py <patch>` puts the DEP-3 header on the patch file of
  that change.
- `ais_changelog.py <changelog>` prepends its entry to the packaging's
  `debian/changelog`.
- `changelogs.py <package> <changelog>` prepends an entry to the
  `debian/changelog` of lomiri-system-settings (`lss`), its extras
  (`extras`), or the phone and cellular plugins (`phone`, `cellular`).
- `notif-edit1.py` edits lomiri-notifications in `~/src/lomiri-notifications`:
  the notification server follows the sending app's notification settings
  (`AppNotificationPolicy`).
- `build-misc.sh <out dir> <package>...` builds those packages from work
  trees under `~/src/*-misc`, in a copy of `host/build-debs.sh`'s chroot and
  the way its `build()` does.
