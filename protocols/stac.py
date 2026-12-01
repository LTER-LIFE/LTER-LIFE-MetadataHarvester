from pystac_client import Client


def harvest_stac(url, max_records=20):
    """Return up to max_records STAC items as dicts (None = no limit)."""
    client = Client.open(url)
    # Let the server and the pager stop at the limit: listing every item first
    # and slicing afterwards downloads the whole catalogue.
    search = client.search(max_items=max_records)
    return [item.to_dict() for item in search.items()]
