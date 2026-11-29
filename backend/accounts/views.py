from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.db.models.deletion import ProtectedError
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.exceptions import APIException, AuthenticationFailed, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from accounts.models import User
from accounts.permissions import SuperuserOnly
from accounts.serializers import (
    ChangePasswordSerializer,
    CurrentUserSerializer,
    LoginSerializer,
    UserSerializer,
)


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class RecordInUse(APIException):
    status_code = 409
    default_detail = "This record is referenced by existing measurements and cannot be deleted."
    default_code = "record_in_use"


@method_decorator(never_cache, name="dispatch")
class CsrfView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        return Response({"csrfToken": get_token(request._request)})


@method_decorator([csrf_protect, never_cache], name="dispatch")
class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(request=request._request, **serializer.validated_data)
        if user is None:
            raise AuthenticationFailed("Incorrect personnel code or password.")
        login(request._request, user)
        get_token(request._request)
        return Response(CurrentUserSerializer(user).data)


@method_decorator(never_cache, name="dispatch")
class CurrentUserView(APIView):
    def get(self, request: Request) -> Response:
        get_token(request._request)
        return Response(CurrentUserSerializer(request.user).data)


@method_decorator([csrf_protect, never_cache], name="dispatch")
class LogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=204)


@method_decorator([csrf_protect, never_cache], name="dispatch")
class ChangePasswordView(APIView):
    def post(self, request: Request) -> Response:
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = request.user
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        update_session_auth_hash(request._request, user)
        return Response(status=204)


@method_decorator(never_cache, name="dispatch")
class UserViewSet(ModelViewSet):
    queryset = User.objects.order_by("username", "id")
    serializer_class = UserSerializer
    permission_classes = [SuperuserOnly]
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["is_active"]
    search_fields = ["username", "first_name", "last_name"]

    def perform_destroy(self, instance: User) -> None:
        if instance.pk == self.request.user.pk:
            raise ValidationError({"detail": "You cannot delete your own account."})
        try:
            instance.delete()
        except ProtectedError as error:
            raise RecordInUse(
                "This user has recorded measurements and cannot be deleted. Deactivate the account instead."
            ) from error
