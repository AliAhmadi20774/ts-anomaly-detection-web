from django.db import InterfaceError, OperationalError
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.exceptions import APIException
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from dat_imports.permissions import CanImportDat, CanPreviewDat
from dat_imports.importer import DatImportService
from dat_imports.preview import DatPreviewService
from dat_imports.serializers import DatPreviewSerializer


class DatImportUnavailable(APIException):
    status_code = 503
    default_detail = "The database could not finish this import. Check recent batches before retrying."
    default_code = "dat_import_unavailable"


@method_decorator(never_cache, name="dispatch")
class DatPreviewView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [CanPreviewDat]

    def post(self, request) -> Response:
        serializer = DatPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        preview = DatPreviewService().preview(data["files"], data["device_type"])
        return Response({**preview, "previewed_by_code": request.user.username})


@method_decorator(never_cache, name="dispatch")
class DatImportView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [CanImportDat]

    def post(self, request) -> Response:
        try:
            serializer = DatPreviewSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            result = DatImportService().import_files(data["files"], request.user, data["device_type"])
        except (OperationalError, InterfaceError) as error:
            raise DatImportUnavailable() from error
        return Response(result)
