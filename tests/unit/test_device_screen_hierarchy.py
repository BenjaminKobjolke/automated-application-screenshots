"""Tests for parsing Android's visible UI hierarchy."""

import pytest

from screenshot_tool.live_types import LiveError


def test_find_text_node_matches_exact_text_or_content_description():
    from screenshot_tool.device_screen import find_text_node

    xml = """<hierarchy>
      <node text="Documents" content-desc="" bounds="[10,20][110,60]" />
      <node text="" content-desc="USE THIS FOLDER" bounds="[20,80][220,120]" />
    </hierarchy>"""

    assert find_text_node(xml, "Documents", None, None).center == (60, 40)
    assert find_text_node(xml, "USE THIS FOLDER", None, None).label == "USE THIS FOLDER"


def test_extract_visible_text_reads_text_and_content_descriptions():
    from screenshot_tool.device_screen import extract_visible_text

    xml = """<hierarchy>
      <node text="Readable" content-desc="" />
      <node text="" content-desc="DOCUMENT_READ_OK:abc123" />
      <node text="" content-desc="" />
    </hierarchy>"""

    assert extract_visible_text(xml) == ["Readable", "DOCUMENT_READ_OK:abc123"]


def test_find_text_node_matches_content_description_when_text_is_also_present():
    from screenshot_tool.device_screen import find_text_node

    xml = '<node text="Button" content-desc="Open folder" bounds="[10,20][110,60]" />'

    node = find_text_node(xml, "Open folder", None, None)

    assert node.label == "Button"
    assert node.center == (60, 40)


def test_find_text_node_supports_contains_and_index():
    from screenshot_tool.device_screen import find_text_node
    from screenshot_tool.live_input import TextMatch

    xml = """<hierarchy>
      <node text="Documents" content-desc="" bounds="[0,0][20,20]" />
      <node text="Documents from SD card" content-desc="" bounds="[20,0][40,20]" />
    </hierarchy>"""

    node = find_text_node(xml, "Documents", TextMatch.CONTAINS, 1)
    assert node.label == "Documents from SD card"
    assert node.center == (30, 10)


def test_find_text_node_reports_visible_labels_when_missing():
    from screenshot_tool.device_screen import find_text_node

    xml = '<node text="Documents" bounds="[0,0][20,20]" />'

    with pytest.raises(LiveError, match="Documents"):
        find_text_node(xml, "Missing", None, None)


def test_find_text_node_requires_index_for_ambiguous_matches():
    from screenshot_tool.device_screen import find_text_node

    xml = """<hierarchy>
      <node text="Documents" bounds="[0,0][20,20]" />
      <node text="Documents" bounds="[20,0][40,20]" />
    </hierarchy>"""

    with pytest.raises(LiveError, match="index"):
        find_text_node(xml, "Documents", None, None)


def test_matching_text_nodes_include_actionable_ancestor_attributes():
    from screenshot_tool.device_hierarchy import matching_text_nodes, text_node_diagnostic
    from screenshot_tool.live_input import TextMatch

    xml = """<hierarchy>
      <node class="android.widget.ListView" resource-id="android:id/list"
            clickable="false" bounds="[0,0][400,800]">
        <node class="android.widget.FrameLayout" resource-id="com.android.documentsui:id/item_root"
              clickable="true" bounds="[0,100][400,180]">
          <node class="android.widget.TextView" text="Downloads" content-desc=""
                clickable="false" bounds="[48,120][180,160]" />
        </node>
      </node>
    </hierarchy>"""

    _visible, nodes = matching_text_nodes(xml, "Downloads", TextMatch.EXACT)

    assert len(nodes) == 1
    assert nodes[0].actionable is True
    row = nodes[0].ancestry[1]
    assert row.class_name == "android.widget.FrameLayout"
    assert row.resource_id == "com.android.documentsui:id/item_root"
    assert row.clickable == "true"
    assert row.bounds == "[0,100][400,180]"
    diagnostic = text_node_diagnostic(nodes[0])
    assert "index=0" in diagnostic
    assert "actionable=true" in diagnostic
    assert "com.android.documentsui:id/item_root" in diagnostic
    assert 'bounds="[0,100][400,180]"' in diagnostic
