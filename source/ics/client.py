import re

from .errors import ProtocolError


CALENDARS = "/api/v1/calendars"
RESOURCE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def resource_id(value):
    if not isinstance(value, str) or not RESOURCE_ID.fullmatch(value):
        raise ProtocolError("invalid_resource_id")
    return value


class Client:
    def __init__(self, transport):
        self.request = transport.request

    def list_calendars(self, *, external_id=None, cursor=None, limit=None):
        if external_id is not None and cursor is not None:
            raise ValueError("exact lookup cannot use a cursor")
        return self.request("GET", CALENDARS, status=200, scoped=False, params={
            "external_id": external_id, "cursor": cursor, "limit": limit,
        })

    def lookup_calendar(self, external_id):
        items = self.list_calendars(external_id=external_id).data.get("items")
        if not isinstance(items, list) or len(items) > 1:
            raise ProtocolError("invalid_calendar_lookup")
        if not items:
            return None
        if not isinstance(items[0], dict) or items[0].get("external_id") != external_id:
            raise ProtocolError("invalid_calendar_lookup")
        return resource_id(items[0].get("id"))

    def create_calendar(self, external_id, *, metadata=None):
        body = {"external_id": external_id}
        if metadata is not None:
            body["metadata"] = metadata
        return self.request("POST", CALENDARS, status=201, body=body)

    def get_calendar(self, calendar_id):
        return self.request("GET", self._calendar(calendar_id), status=200)

    def update_calendar(self, calendar_id, revision, metadata):
        return self.request("PATCH", self._calendar(calendar_id), status=200,
                            revision=revision, body={"metadata": metadata})

    def delete_calendar(self, calendar_id, revision):
        return self.request("DELETE", self._calendar(calendar_id), status=204,
                            revision=revision, scoped=False)

    def rotate_token(self, calendar_id, revision):
        return self.request("POST", self._calendar(calendar_id) + "/rotate-token", status=200, revision=revision)

    def list_events(self, calendar_id, *, cursor=None, limit=None):
        return self.request("GET", self._calendar(calendar_id) + "/events", status=200,
                            params={"cursor": cursor, "limit": limit})

    def get_event(self, calendar_id, event_id):
        return self.request("GET", self._event(calendar_id, event_id), status=200)

    def create_event(self, calendar_id, revision, component):
        return self.request("POST", self._calendar(calendar_id) + "/events", status=201,
                            revision=revision, body={"component": component})

    def replace_event(self, calendar_id, event_id, revision, component):
        return self.request("PUT", self._event(calendar_id, event_id), status=200,
                            revision=revision, body={"component": component})

    def update_event(self, calendar_id, event_id, revision, patch):
        return self.request("PATCH", self._event(calendar_id, event_id), status=200, revision=revision, body=patch)

    def delete_event(self, calendar_id, event_id, revision):
        return self.request("DELETE", self._event(calendar_id, event_id), status=204, revision=revision)

    def batch_upsert(self, calendar_id, revision, events):
        return self.request("POST", self._calendar(calendar_id) + "/events:batch", status=200,
                            revision=revision, body={"events": events})

    def replace_snapshot(self, calendar_id, revision, events):
        return self.request("PUT", self._calendar(calendar_id) + "/events", status=200,
                            revision=revision, body={"events": events})

    def clear_events(self, calendar_id, revision):
        return self.request("DELETE", self._calendar(calendar_id) + "/events", status=204, revision=revision)

    @staticmethod
    def _calendar(calendar_id):
        return f"{CALENDARS}/{resource_id(calendar_id)}"

    def _event(self, calendar_id, event_id):
        return f"{self._calendar(calendar_id)}/events/{resource_id(event_id)}"
