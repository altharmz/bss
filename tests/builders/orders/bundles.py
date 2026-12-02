"""TMF622 requests for changing an existing bundle."""

from tests import apidata


def modify_bundle(product_id, *children, offering=None):
    body = apidata.delete_item(str(product_id)) | {"action": "modify"}
    if children:
        body["productOrderItem"] = list(children)
    if offering is not None:
        body["productOffering"] = apidata.add_item(offering)["productOffering"]
    return body
