"""
Zenodo -> LTER-LIFE mapping, one test group per row of the reviewed mapping
workbook (Zenodo-LTER-LIFE-mapping V3). Records are small InvenioRDM JSON
dicts built for each rule.
"""
import pytest

from converters.zenodo_mapper import map_zenodo_record_to_lterlife


def field(record, name):
    return map_zenodo_record_to_lterlife(record)[name]


def value(record, name):
    return field(record, name)["value"]


def meta(**metadata):
    return {"metadata": metadata}


# ---------------------------------------------------------------- Date

@pytest.mark.parametrize("record, expected", [
    ({"updated": "2022-06-01T13:44:03.528569+00:00", "created": "2021-06-17T00:00:00+00:00"}, "*2022-06-01"),
    ({"created": "2021-06-17T10:00:00+00:00"}, "*2021-06-17"),                      # updated missing
    ({"updated": "2022-06-01T23:30:00-02:00"}, "*2022-06-02"),                      # converted to UTC
    ({"updated": "not a date", "created": "2021-06-17T10:00:00Z"}, "*2021-06-17"),  # invalid -> created
    ({"updated": "nonsense"}, "-"),
    ({"metadata": {"publication_date": "2020-01-01"}}, "-"),                        # resource dates not used
])
def test_date_uses_updated_then_created_in_utc(record, expected):
    assert value(record, "Date (metadata record)") == expected


# ---------------------------------------------------------------- Language

def test_language_tags_are_evidence_only():
    record = meta(additional_titles=[{"title": "Titel", "lang": {"id": "nld"}}],
                  languages=[{"id": "eng"}])
    entry = field(record, "Language (metadata)")
    assert entry["value"] == "-"
    assert "nld" in entry["review"][0]


def test_language_resource_language_is_ignored():
    entry = field(meta(languages=[{"id": "eng"}]), "Language (metadata)")
    assert entry["value"] == "-" and "review" not in entry


# ---------------------------------------------------------------- No coverage fields

@pytest.mark.parametrize("name", [
    "Responsible party", "Email of the responsible organization or individual",
    "spatialResolutionInMeters", "levelOfDetail", "Reference system", "Temporal resolution",
])
def test_no_coverage_fields_stay_blank(name):
    record = meta(creators=[{"person_or_org": {"name": "A"}}],
                  contributors=[{"person_or_org": {"name": "B"}, "role": {"id": "datamanager"}}],
                  locations={"features": [{"geometry": {"type": "Point", "coordinates": [5, 52]}}]})
    assert value(record, name) == "-"


# ---------------------------------------------------------------- Landing page, Title, Description

def test_landing_page_is_self_html_only():
    record = {"links": {"self_html": "https://zenodo.org/records/1", "self": "https://zenodo.org/api/records/1"},
              "metadata": {"related_identifiers": [{"identifier": "https://example.org"}]}}
    assert value(record, "Landing page") == "https://zenodo.org/records/1"
    assert value({}, "Landing page") == "-"


def test_title_is_main_title_only():
    record = meta(title="Main", additional_titles=[{"title": "Other", "type": {"id": "alternative-title"}}])
    assert value(record, "Title") == "Main"


def test_description_plain_text_is_copied():
    assert value(meta(description="Plain & simple."), "Description") == "Plain & simple."


def test_description_html_is_removed_but_structure_kept():
    html = ('<p>First paragraph with <a href="https://x.org">a link</a>.</p>'
            '<ul><li>one</li><li>two</li></ul><p>Last&nbsp;one.</p>')
    text = value(meta(description=html), "Description")
    assert "<" not in text and "https://x.org" not in text
    assert "First paragraph with a link." in text
    assert "- one\n- two" in text
    assert text.endswith("Last\xa0one.")
    assert "\n\n" in text


# ---------------------------------------------------------------- Identifier

def test_identifier_is_the_version_doi():
    record = {"pids": {"doi": {"identifier": "10.5281/zenodo.2"}},
              "parent": {"pids": {"doi": {"identifier": "10.5281/zenodo.1"}}},
              "links": {"self_html": "https://zenodo.org/records/2"}}
    assert value(record, "Identifier") == "10.5281/zenodo.2"


def test_identifier_falls_back_to_record_url():
    assert value({"links": {"self_html": "https://zenodo.org/records/2"}}, "Identifier") == \
        "https://zenodo.org/records/2"


# ---------------------------------------------------------------- Resource type

@pytest.mark.parametrize("zenodo_id, label", [
    ("dataset", "Dataset"), ("event", "Event"), ("model", "Model"), ("workflow", "Workflow"),
    ("software", "Software"), ("physicalobject", "Physical Object"), ("video", "Audiovisual"),
    ("publication-datapaper", "Data Paper"), ("publication-annotationcollection", "Collection"),
    ("image", "Image"), ("image-plot", "Image"), ("lesson", "Interactive Resource"),
])
def test_resource_type_mapping(zenodo_id, label):
    entry = field(meta(resource_type={"id": zenodo_id}), "Resource type")
    assert entry["value"] == f"*{label}"
    assert entry["source_id"] == zenodo_id


@pytest.mark.parametrize("zenodo_id", ["publication-article", "poster", "other"])
def test_unmatched_resource_type_is_never_dataset(zenodo_id):
    entry = field(meta(resource_type={"id": zenodo_id}), "Resource type")
    assert entry["value"] == "-"
    assert entry["review"]


# ---------------------------------------------------------------- Keywords

def test_keywords_from_subjects_without_duplicates():
    record = meta(subjects=[{"subject": "Seagrass"}, {"subject": "seagrass"}, {"subject": "Wadden Sea"},
                            {"id": "euroscivoc:123"}])
    entry = field(record, "Keyword")
    assert entry["value"] == ["Seagrass", "Wadden Sea"]
    assert "euroscivoc:123" in entry["review"][0]


# ---------------------------------------------------------------- Creator

def test_creators_keep_order_and_use_names():
    record = meta(creators=[
        {"person_or_org": {"type": "personal", "name": "Folmer, Eelke O."}},
        {"person_or_org": {"type": "personal", "given_name": "Ann", "family_name": "Smit"}},
        {"person_or_org": {"type": "organizational", "name": "NIOZ"}},
    ])
    assert value(record, "Creator") == ["Folmer, Eelke O.", "Smit, Ann", "NIOZ"]


# ---------------------------------------------------------------- Contact point

def test_contact_point_only_contactperson_role_deduplicated():
    orcid = [{"scheme": "orcid", "identifier": "0000-0001"}]
    record = meta(
        creators=[{"person_or_org": {"name": "Smit, Ann", "identifiers": orcid}, "role": {"id": "contactperson"}},
                  {"person_or_org": {"name": "Jansen, Bob"}}],
        contributors=[{"person_or_org": {"name": "A. Smit", "identifiers": orcid}, "role": {"id": "contactperson"}},
                      {"person_or_org": {"name": "Data Desk"}, "role": {"id": "contactperson"}},
                      {"person_or_org": {"name": "Manager"}, "role": {"id": "datamanager"}}],
    )
    assert value(record, "Contact point") == ["*Smit, Ann", "*Data Desk"]


def test_contact_point_blank_without_role():
    assert value(meta(creators=[{"person_or_org": {"name": "A"}}]), "Contact point") == "-"


# ---------------------------------------------------------------- Publisher

def test_publisher_copied_as_supplied():
    assert value(meta(publisher="Zenodo"), "Publisher") == "Zenodo"
    assert value(meta(), "Publisher") == "-"                      # never defaulted to Zenodo


# ---------------------------------------------------------------- Spatial coverage

def test_spatial_coverage_places_points_and_boxes():
    record = meta(locations={"features": [
        {"place": "Wadden Sea"},
        {"geometry": {"type": "Point", "coordinates": [5.2, 53.3]}},
        {"geometry": {"type": "Polygon", "coordinates": [[[4, 52], [6, 52], [6, 54], [4, 54], [4, 52]]]}},
        {"geometry": {"type": "LineString", "coordinates": [[4, 52], [6, 53]]}},
    ]})
    entry = field(record, "Spatial coverage")
    assert entry["value"] == ["*Wadden Sea", "*POINT (5.2 53.3)",
                              "*BBOX (west 4.0, south 52.0, east 6.0, north 54.0)"]
    assert "LineString" in entry["review"][0]


def test_spatial_coverage_blank_when_missing():
    assert value(meta(), "Spatial coverage") == "-"


# ---------------------------------------------------------------- Temporal coverage

def test_temporal_coverage_uses_collected_or_valid():
    record = meta(dates=[{"date": "2010/2015", "type": {"id": "collected"}},
                         {"date": "2020-01-01", "type": {"id": "issued"}}])
    assert value(record, "Temporal coverage") == "*2010/2015"


def test_temporal_coverage_flags_disjoint_periods_instead_of_merging():
    record = meta(dates=[{"date": "2010/2012", "type": {"id": "collected"}},
                         {"date": "2018/2019", "type": {"id": "collected"}}])
    entry = field(record, "Temporal coverage")
    assert entry["value"] == "-" and "2010/2012" in entry["review"][0]


def test_temporal_coverage_created_date_only_flagged():
    entry = field(meta(dates=[{"date": "2015", "type": {"id": "created"}}]), "Temporal coverage")
    assert entry["value"] == "-" and "created" in entry["review"][0]


# ---------------------------------------------------------------- License

def test_listed_licence_gets_label_uri_and_na():
    entry = field(meta(rights=[{"id": "cc-by-4.0", "title": {"en": "Creative Commons Attribution 4.0"}}]),
                  "License")
    assert entry["value"] == "*CC BY 4.0"
    assert entry["uri"] == "http://www.ebi.ac.uk/swo/license/SWO_1000065"
    assert entry["free_text"] == "NA"


def test_unlisted_single_licence_is_other_with_full_name():
    entry = field(meta(rights=[{"id": "odc-by-1.0", "title": {"en": "Open Data Commons Attribution"}}]),
                  "License")
    assert entry["value"] == "*Other (not listed)"
    assert entry["free_text"] == "Open Data Commons Attribution"


def test_custom_licence_without_id_is_other():
    entry = field(meta(rights=[{"title": {"en": "My own licence"}}]), "License")
    assert entry["value"] == "*Other (not listed)" and entry["free_text"] == "My own licence"


def test_multiple_licences_are_flagged():
    entry = field(meta(rights=[{"id": "cc-by-4.0"}, {"id": "mit"}]), "License")
    assert entry["value"] == "-" and entry["review"]


# ---------------------------------------------------------------- Access rights

@pytest.mark.parametrize("status, label", [
    ("open", "Open access"), ("restricted", "Restricted access"),
    ("embargoed", "Embargoed access"), ("metadata-only", "Metadata only access"),
])
def test_access_rights(status, label):
    assert value({"access": {"status": status}}, "Access rights") == label


def test_unknown_access_status_is_flagged():
    entry = field({"access": {"status": "mixed"}}, "Access rights")
    assert entry["value"] == "-" and entry["review"]


# ---------------------------------------------------------------- Access URL and Size

def files(*entries):
    return {"files": {"count": len(entries), "entries": {e["key"]: e for e in entries}}}


def test_access_url_and_size_for_one_file():
    record = files({"key": "a.csv", "size": 120, "mimetype": "text/csv",
                    "links": {"content": "https://zenodo.org/api/records/1/files/a.csv/content"}})
    url = field(record, "Access URL")
    assert url["value"] == "*https://zenodo.org/api/records/1/files/a.csv/content"
    assert url["distributions"] == [{"url": "https://zenodo.org/api/records/1/files/a.csv/content",
                                     "size": 120, "mimetype": "text/csv"}]
    size = field(record, "Size (byte size)")
    assert size["value"] == "120" and size["unit"] == "bytes"


def test_several_files_keep_urls_but_size_is_flagged():
    record = files({"key": "a", "size": 1, "links": {"content": "https://z/a/content"}},
                   {"key": "b", "size": 2, "links": {"content": "https://z/b/content"}})
    assert value(record, "Access URL") == ["*https://z/a/content", "*https://z/b/content"]
    size = field(record, "Size (byte size)")
    assert size["value"] == "-" and size["review"]


def test_access_url_from_attached_file_list():
    record = files({"key": "a", "size": 5})                  # search result: no links
    record["file_list"] = {"entries": [{"key": "a", "size": 5, "links": {"content": "https://z/a/content"}}]}
    assert value(record, "Access URL") == "*https://z/a/content"


def test_no_files_flags_access_url():
    entry = field({"access": {"status": "restricted"}}, "Access URL")
    assert entry["value"] == "-" and entry["review"]
    assert value({}, "Size (byte size)") == "-"


def test_files_without_links_are_flagged():
    entry = field(files({"key": "a", "size": 5}), "Access URL")
    assert entry["value"] == "-" and "no download link" in entry["review"][0]


# ---------------------------------------------------------------- Dataset format

def test_format_from_declared_formats():
    assert value(meta(formats=["text/csv"]), "Dataset format (distributionFormat)") == "*CSV"


@pytest.mark.parametrize("formats", [[], ["text/csv", "application/zip"], ["application/x-netcdf"]])
def test_missing_ambiguous_or_unknown_format_is_flagged(formats):
    entry = field(meta(formats=formats), "Dataset format (distributionFormat)")
    assert entry["value"] == "-" and entry["review"]


def test_format_not_guessed_from_file_mimetypes():
    record = files({"key": "a.csv", "size": 1, "mimetype": "text/csv", "links": {"content": "https://z/a"}})
    assert value(record, "Dataset format (distributionFormat)") == "-"


# ---------------------------------------------------------------- robustness

def test_empty_record_maps_every_field_to_blank():
    mapped = map_zenodo_record_to_lterlife({})
    assert all(entry["value"] == "-" for entry in mapped.values())
