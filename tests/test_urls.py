"""Offline URL builder tests; no DEVONthink, objc, or Apple Events involved."""
from pathlib import Path
import unittest
from unittest.mock import Mock
from urllib.parse import quote

import pydt4
from pydt4 import Record, urls
from pydt4.aevent import EnumValue, index_spec, unpack

URL_SYMBOLS = (
    "ITEM_SCHEME", "COMMAND_SCHEME", "item_link", "reading_list_url",
    "command_url", "search_url", "clip_url", "note_url", "create_markdown_url",
    "create_text_url", "create_html_url", "create_formatted_note_url",
    "create_pdf_url", "create_rtf_url", "create_web_archive_url",
    "create_bookmark_url", "create_group_url", "open_workspace_url",
    "preference_url", "assistant_url", "purchase_url",
)


class FakeRecord:
    def __init__(self, uuid):
        self.uuid = uuid


class CountingRecord:
    def __init__(self, uuid):
        self._uuid = uuid
        self.reads = 0

    @property
    def uuid(self):
        self.reads += 1
        return self._uuid


class UrlTests(unittest.TestCase):
    def test_schemes_and_static_urls(self):
        self.assertEqual(urls.ITEM_SCHEME, "x-devonthink-item://")
        self.assertEqual(urls.COMMAND_SCHEME, "x-devonthink://")
        self.assertEqual(urls.reading_list_url(), "x-devonthink-item://readinglist")
        self.assertEqual(urls.assistant_url(), "x-devonthink://assistant")
        self.assertEqual(urls.purchase_url(), "x-devonthink://purchase")

    def test_encoding_of_special_and_utf8_characters(self):
        self.assertEqual(urls.command_url("clip", location="a b"),
                         "x-devonthink://clip?location=a%20b")
        self.assertEqual(urls.command_url("clip", location="http://www.devontechnologies.com"),
                         "x-devonthink://clip?location=http%3A%2F%2Fwww.devontechnologies.com")
        self.assertEqual(urls.command_url("clip", location="a&b=c#d%+"),
                         "x-devonthink://clip?location=a%26b%3Dc%23d%25%2B")
        self.assertEqual(urls.command_url("note", text="中文"),
                         "x-devonthink://note?text=%E4%B8%AD%E6%96%87")
        self.assertEqual(urls.command_url("note", text="a+b"),
                         "x-devonthink://note?text=a%2Bb")
        self.assertEqual(urls.command_url("clip", location=Path("/tmp/a b.pdf")),
                         "x-devonthink://clip?location=%2Ftmp%2Fa%20b.pdf")

    def test_item_link_basics_and_casing(self):
        self.assertEqual(urls.item_link("AbC-123"), "x-devonthink-item://AbC-123")
        self.assertEqual(urls.item_link("x-devonthink-item://AbC-123?page=3#anchor"),
                         "x-devonthink-item://AbC-123")
        self.assertEqual(urls.item_link(FakeRecord("AbC-123")), "x-devonthink-item://AbC-123")
        self.assertEqual(urls.item_link(FakeRecord("x-devonthink-item://AbC?x=1")),
                         "x-devonthink-item://AbC")

    def test_item_link_target_errors(self):
        with self.assertRaises(ValueError):
            urls.item_link("")
        with self.assertRaises(ValueError):
            urls.item_link(FakeRecord(""))
        with self.assertRaises(TypeError):
            urls.item_link(123)
        with self.assertRaises(TypeError):
            urls.item_link(FakeRecord(None))

    def test_item_link_zero_and_one_based_values(self):
        self.assertEqual(urls.item_link("U", page=0), "x-devonthink-item://U?page=0")
        self.assertEqual(urls.item_link("U", line=0), "x-devonthink-item://U?line=0")
        self.assertEqual(urls.item_link("U", row=1), "x-devonthink-item://U?row=1")
        self.assertEqual(urls.item_link("U", start=0, length=1),
                         "x-devonthink-item://U?start=0&length=1")
        self.assertEqual(urls.item_link("U", search="a b&c"),
                         "x-devonthink-item://U?search=a%20b%26c")
        self.assertEqual(urls.item_link("U", time=12.5),
                         "x-devonthink-item://U?time=12.5")

    def test_item_link_validation(self):
        for kwargs in ({"page": -1}, {"line": -1}, {"row": 0}, {"start": -1},
                       {"start": 0, "length": 0}, {"length": 1}, {"app": "DEVONthink"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                urls.item_link("U", **kwargs)

    def test_item_link_flags_and_app(self):
        self.assertEqual(urls.item_link("U", reveal=True), "x-devonthink-item://U?reveal=1")
        self.assertEqual(urls.item_link("U", opentab=True), "x-devonthink-item://U?opentab=1")
        self.assertEqual(urls.item_link("U", reveal=False), "x-devonthink-item://U")
        self.assertEqual(urls.item_link("U", openexternally=True, app="DEVONthink Pro"),
                         "x-devonthink-item://U?openexternally=1&app=DEVONthink%20Pro")

    def test_item_link_parameter_order(self):
        self.assertEqual(
            urls.item_link("U", page=1, line=2, row=3, search="s", section="sec",
                           start=0, length=5, time="t", reveal=True, opentab=True,
                           openexternally=True, app="DT"),
            "x-devonthink-item://U?page=1&line=2&row=3&search=s&section=sec&start=0"
            "&length=5&time=t&reveal=1&opentab=1&openexternally=1&app=DT")

    def test_command_url_forms(self):
        self.assertEqual(urls.command_url("assistant"), "x-devonthink://assistant")
        self.assertEqual(urls.command_url("x-devonthink://assistant"), "x-devonthink://assistant")
        self.assertEqual(urls.command_url("createHTML", source="<p>x</p>"),
                         "x-devonthink://createHTML?source=%3Cp%3Ex%3C%2Fp%3E")
        self.assertEqual(urls.command_url("open-workspace", name="Work Space"),
                         "x-devonthink://open-workspace?name=Work%20Space")
        self.assertEqual(urls.command_url("clip", hide=True), "x-devonthink://clip?hide=1")
        self.assertEqual(urls.command_url("clip", hide=False), "x-devonthink://clip?hide=0")
        self.assertNotIn("?", urls.command_url("clip"))
        for bad in ("", "1bad", "bad space", "a_b", "a/b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                urls.command_url(bad)

    def test_tags(self):
        self.assertEqual(urls.search_url("q", tags="single tag"),
                         "x-devonthink://search?query=q&tags=single%20tag")
        self.assertEqual(urls.search_url("q", tags=["a b", "c"]),
                         "x-devonthink://search?query=q&tags=a%20b,c")
        self.assertEqual(urls.search_url("q", tags="a,b"),
                         "x-devonthink://search?query=q&tags=a%2Cb")
        self.assertEqual(urls.search_url("q", tags=[]), "x-devonthink://search?query=q")
        self.assertEqual(urls.search_url("q", tags=[""]), "x-devonthink://search?query=q")
        self.assertEqual(urls.search_url("q", tags=""), "x-devonthink://search?query=q")

    def test_destination_forms(self):
        self.assertEqual(urls.note_url(text="t", destination="AbC"),
                         "x-devonthink://note?text=t&destination=AbC")
        self.assertEqual(urls.note_url(text="t", destination=FakeRecord("AbC")),
                         "x-devonthink://note?text=t&destination=AbC")
        self.assertEqual(urls.note_url(text="t", destination="x-devonthink-item://AbC?x=1"),
                         "x-devonthink://note?text=t&destination=AbC")

    def test_command_url_normalizes_destination_once(self):
        record = CountingRecord("AbC")
        self.assertEqual(urls.command_url("createMarkdown", text="hi", destination=record),
                         "x-devonthink://createMarkdown?text=hi&destination=AbC")
        self.assertEqual(record.reads, 1)
        self.assertEqual(urls.command_url("createMarkdown", text="hi",
                                          destination="x-devonthink-item://AbC?x=1#frag"),
                         "x-devonthink://createMarkdown?text=hi&destination=AbC")

    def test_numeric_parameters_reject_bool(self):
        for key in ("page", "line", "row", "start", "length", "time"):
            with self.subTest(item_link=key), self.assertRaises(TypeError):
                urls.item_link("U", **{key: True})
        for key in ("page", "line", "row", "start", "length", "time", "width", "reader"):
            with self.subTest(command_url=key), self.assertRaises(TypeError):
                urls.command_url("createPDF", **{key: True})
        with self.assertRaises(TypeError):
            urls.create_pdf_url("http://x", width=True)
        with self.assertRaises(TypeError):
            urls.clip_url(reader=True)
        self.assertEqual(urls.command_url("clip", time=3), "x-devonthink://clip?time=3")

    def test_typed_commands(self):
        self.assertEqual(urls.search_url("x", tags=["t"], hide=True),
                         "x-devonthink://search?query=x&tags=t&hide=1")
        self.assertEqual(urls.clip_url(location="http://x"),
                         "x-devonthink://clip?location=http%3A%2F%2Fx")
        self.assertEqual(
            urls.clip_url(title="T", comment="C", location="L", tags=["a"], destination="U",
                          referrer="R", selection="S", hide=True, noselector=True, reader=0),
            "x-devonthink://clip?title=T&comment=C&location=L&tags=a&destination=U"
            "&referrer=R&selection=S&hide=1&noselector=1&reader=0")
        self.assertEqual(urls.note_url(title="T", text="Body"),
                         "x-devonthink://note?title=T&text=Body")
        self.assertEqual(urls.create_markdown_url("hello"),
                         "x-devonthink://createMarkdown?text=hello")
        self.assertEqual(urls.create_text_url(location="file:///a b"),
                         "x-devonthink://createText?location=file%3A%2F%2F%2Fa%20b")
        self.assertEqual(urls.create_html_url(source="<p>x</p>"),
                         "x-devonthink://createHTML?source=%3Cp%3Ex%3C%2Fp%3E")
        self.assertEqual(urls.create_formatted_note_url(location="http://x"),
                         "x-devonthink://createFormattedNote?location=http%3A%2F%2Fx")
        self.assertEqual(urls.create_pdf_url("http://x", width=100, paginated=False, reader=0),
                         "x-devonthink://createPDF?location=http%3A%2F%2Fx&width=100"
                         "&paginated=0&reader=0")
        self.assertEqual(urls.create_rtf_url(selection="hello"),
                         "x-devonthink://createRTF?selection=hello")
        self.assertEqual(urls.create_web_archive_url("http://x"),
                         "x-devonthink://createWebArchive?location=http%3A%2F%2Fx")
        self.assertEqual(urls.create_bookmark_url("http://x"),
                         "x-devonthink://createBookmark?location=http%3A%2F%2Fx")
        self.assertEqual(urls.create_group_url("Group Name"),
                         "x-devonthink://createGroup?title=Group%20Name")
        self.assertEqual(urls.open_workspace_url("Work Space"),
                         "x-devonthink://open-workspace?name=Work%20Space")
        self.assertEqual(urls.preference_url("Key", True),
                         "x-devonthink://preference?key=Key&value=yes")
        self.assertEqual(urls.preference_url("Key", False),
                         "x-devonthink://preference?key=Key&value=no")
        self.assertEqual(urls.preference_url("Key", "custom"),
                         "x-devonthink://preference?key=Key&value=custom")

    def test_typed_commands_require_a_payload(self):
        for builder in (urls.create_markdown_url, urls.create_text_url):
            with self.subTest(builder=builder.__name__), self.assertRaises(ValueError):
                builder()
        for builder in (urls.create_html_url, urls.create_formatted_note_url,
                        urls.create_rtf_url):
            with self.subTest(builder=builder.__name__), self.assertRaises(ValueError):
                builder()

    def test_quote_matches_stdlib(self):
        raw = 'a b:/&=#%+?中文'
        self.assertIn(quote(raw, safe=""), urls.command_url("note", text=raw))


class TopLevelExportTests(unittest.TestCase):
    def test_module_and_all_public_symbols_are_reexported(self):
        self.assertIs(pydt4.urls, urls)
        for name in URL_SYMBOLS:
            with self.subTest(name=name):
                self.assertIs(getattr(pydt4, name), getattr(urls, name))
                self.assertIn(name, pydt4.__all__)

    def test_all_is_unique_and_resolvable(self):
        self.assertEqual(len(pydt4.__all__), len(set(pydt4.__all__)))
        for name in pydt4.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(pydt4, name))


class RecordItemLinkTests(unittest.TestCase):
    def make_record(self, uuid):
        bridge = Mock()
        bridge.get.return_value = uuid
        return Record(bridge, index_spec('DTrc', 1)), bridge

    def test_item_link_reads_uuid_once(self):
        record, bridge = self.make_record("AbC-123")
        self.assertEqual(record.item_link(page=0, reveal=True),
                         "x-devonthink-item://AbC-123?page=0&reveal=1")
        bridge.get.assert_called_once()
        spec = bridge.get.call_args.args[0].coerce('reco')
        self.assertEqual(unpack(spec.keyword('seld')), EnumValue('UUID'))

    def test_item_link_matches_url_helper_parameters(self):
        params = dict(page=1, line=2, row=3, search="s", section="sec", start=0,
                      length=5, time=12.5, reveal=True, opentab=True,
                      openexternally=True, app="DEVONthink Pro")
        record, bridge = self.make_record("AbC-123")
        self.assertEqual(record.item_link(**params),
                         urls.item_link("AbC-123", **params))
        self.assertEqual(bridge.get.call_count, 1)

    def test_item_link_without_flags_is_bare_link(self):
        record, bridge = self.make_record("x-devonthink-item://AbC?x=1")
        self.assertEqual(record.item_link(), "x-devonthink-item://AbC")
        self.assertEqual(bridge.get.call_count, 1)

    def test_item_link_requires_keyword_arguments(self):
        record, _ = self.make_record("AbC")
        with self.assertRaises(TypeError):
            record.item_link(0)

    def test_item_link_propagates_validation(self):
        record, _ = self.make_record("AbC")
        with self.assertRaises(ValueError):
            record.item_link(app="DEVONthink")

    def test_item_link_decodes_string_uuid_only(self):
        record, _ = self.make_record(None)
        with self.assertRaises(TypeError):
            record.item_link()


if __name__ == "__main__":
    unittest.main()
