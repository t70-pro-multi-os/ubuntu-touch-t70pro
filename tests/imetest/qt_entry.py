#!/usr/bin/python3
# A Qt 5 window with one line edit; writes its text to the file given as
# argument each time it changes.
import sys
from PyQt5.QtWidgets import QApplication, QLineEdit

out = sys.argv[1]
app = QApplication(sys.argv[:1])
edit = QLineEdit()
edit.setWindowTitle("qt-entry")
edit.resize(400, 60)


def changed(text):
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)


edit.textChanged.connect(changed)
open(out, "w").close()
edit.show()
edit.setFocus()
sys.exit(app.exec_())
