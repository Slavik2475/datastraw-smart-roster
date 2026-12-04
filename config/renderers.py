from rest_framework.renderers import BaseRenderer


class CSVRenderer(BaseRenderer):
    """Lets DRF accept ``?format=csv`` content negotiation.

    The export view returns an HttpResponse itself, so this renderer only has
    to satisfy negotiation.
    """

    media_type = "text/csv"
    format = "csv"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data if isinstance(data, (str, bytes)) else ""
