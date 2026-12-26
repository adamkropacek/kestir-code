"""Offline Files previews of local pages with separate assets."""
from pathlib import Path
import tempfile
import unittest

from workspace import get_workspace


class PageAssets(unittest.TestCase):
    def test_scoped_dependencies_and_refresh(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            page = root / 'site'
            (page / 'css').mkdir(parents=True)
            (page / 'index.html').write_text("""
                <link rel=stylesheet href="css/theme.css?v=1">
                <link rel=stylesheet href="../outside.css">
                <link rel=stylesheet href="https://invalid.invalid/a.css">
                <link rel=stylesheet href=".hidden.css">
                <link rel=stylesheet href="link.css">
                <img src="local%20image.png"><img src="missing.png">
                <img src="bad.png"><img src="/local%20image.png">
                <script src="logic.js"></script>""")
            (root / 'outside.css').write_text('outside')
            (page / '.hidden.css').write_text('hidden')
            try:
                (page / 'link.css').symlink_to(root / 'outside.css')
            except OSError:
                pass
            (page / 'bad.png').write_text('not a picture')
            (page / 'local image.png').write_bytes(b'\x89PNG\r\n\x1a\n')
            (page / 'type.woff2').write_bytes(b'wOF2test')
            css = page / 'css/theme.css'
            css.write_text("""@font-face{src:url("../type.woff2")}
                body{background:url(../local%20image.png)}
                i{background:url(%2e%2e/%2e%2e/outside.png)}""")
            (root / 'outside.png').write_bytes(b'\x89PNG\r\n\x1a\n')
            def preview():
                return get_workspace(root, 'preview', 'site/index.html')['assets']
            assets = preview()
            self.assertEqual(list(assets['images']), ['local%20image.png'])
            self.assertEqual(list(assets['sheets']), ['css/theme.css?v=1'])
            self.assertEqual(set(assets['sheets']['css/theme.css?v=1']['urls']),
                             {'../local%20image.png', '../type.woff2'})
            css.write_text('body{color:red}')
            self.assertEqual(preview()['sheets']['css/theme.css?v=1']['css'], 'body{color:red}')
