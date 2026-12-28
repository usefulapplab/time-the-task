#!/usr/bin/env bash
# Build time-the-task_<version>_all.deb into packages/ using dpkg-deb.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-1.0.4}"
OUT="$ROOT/packages"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
PKG="$STAGE/time-the-task_${VERSION}_all"

install -d "$PKG/DEBIAN" \
  "$PKG/usr/bin" \
  "$PKG/usr/lib/time-the-task/time_the_task" \
  "$PKG/usr/share/time-the-task/icons" \
  "$PKG/usr/share/applications" \
  "$PKG/usr/share/metainfo" \
  "$PKG/usr/share/icons/hicolor/scalable/apps" \
  "$PKG/usr/share/doc/time-the-task"

cat > "$PKG/usr/bin/time-the-task" <<'EOF'
#!/usr/bin/env python3
import os
import sys
# Works for /usr and for installs under another prefix such as /usr/local.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib", "time-the-task"))
from time_the_task.app import main
sys.exit(main())
EOF
chmod 755 "$PKG/usr/bin/time-the-task"

for f in __init__.py __main__.py app.py core.py logedit.py theme.py timeline.py xlsx.py; do
  install -m 644 "$ROOT/time_the_task/$f" "$PKG/usr/lib/time-the-task/time_the_task/$f"
done
install -m 644 "$ROOT"/icons/*.svg "$PKG/usr/share/time-the-task/icons/"
install -m 644 "$ROOT/icons/time-the-task.svg" "$PKG/usr/share/icons/hicolor/scalable/apps/time-the-task.svg"
install -m 644 "$ROOT/data/time-the-task.desktop" "$PKG/usr/share/applications/time-the-task.desktop"
install -m 644 "$ROOT/data/io.github.usefulapplab.timethetask.metainfo.xml" "$PKG/usr/share/metainfo/io.github.usefulapplab.timethetask.metainfo.xml"
install -m 644 "$ROOT/LICENSE" "$PKG/usr/share/doc/time-the-task/copyright"
if [ -f "$ROOT/README.md" ]; then
  gzip -9nc "$ROOT/README.md" > "$PKG/usr/share/doc/time-the-task/README.md.gz"
fi
cat > "$PKG/usr/share/doc/time-the-task/changelog" <<EOF
time-the-task ($VERSION) unstable; urgency=medium

  * Initial release.

 -- Useful App Lab <usefulapplab@gmail.com>  Tue, 22 Dec 2026 12:00:00 -0500
EOF
gzip -9n "$PKG/usr/share/doc/time-the-task/changelog"

INSTALLED_SIZE="$(du -ks "$PKG/usr" | cut -f1)"
cat > "$PKG/DEBIAN/control" <<EOF
Package: time-the-task
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.8), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1, xdg-utils
Installed-Size: $INSTALLED_SIZE
Maintainer: Useful App Lab <usefulapplab@gmail.com>
Homepage: https://usefulapplab.github.io/time-the-task/
Description: Top-bar timer for tasks, clients and projects
 Time the Task sits in the top bar. Click the icon, pick a task and it starts
 timing; click another task to switch, and the previous one is stopped and
 logged automatically, with no pop-ups. Timing uses the clock, so closing the
 lid or letting the computer sleep never loses time.
 .
 Manage your task list in the app, see time per task as a chart and table, and
 export a spreadsheet (.xlsx) to your Downloads folder.
EOF

mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$PKG" "$OUT/time-the-task_${VERSION}_all.deb"
echo "Built $OUT/time-the-task_${VERSION}_all.deb"
