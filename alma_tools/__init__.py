"""Alma Tools: Ex Libris Alma workflows that run from a web page or the terminal.

All the processing happens in this package. The PHP pages in web/ only collect
form input, start `python -m alma_tools`, and show what it wrote to the run folder.
See docs/developer-guide.md for how the pieces fit together.
"""

# The release. Change it (and CHANGELOG.md) when tagging: git tag v<version>.
__version__ = "0.1.0"
