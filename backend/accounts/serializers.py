from django.contrib.auth import password_validation, update_session_auth_hash
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.db import transaction
from rest_framework import serializers

from accounts.models import User


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(label="Personnel code")
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class CurrentUserSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ("id", "username", "name", "first_name", "last_name", "is_superuser", "permissions")

    def get_name(self, user: User) -> str:
        return user.get_full_name() or user.username

    def get_permissions(self, user: User) -> list[str]:
        return sorted(user.get_all_permissions())


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_current_password(self, value: str) -> str:
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value: str) -> str:
        user = self.context["request"].user
        password_validation.validate_password(value, user=user)
        return value


class UserSerializer(serializers.ModelSerializer):
    username = serializers.CharField(
        label="Personnel code",
        max_length=150,
        validators=[UnicodeUsernameValidator()],
    )
    password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=False,
        trim_whitespace=False,
    )
    name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "password",
            "first_name",
            "last_name",
            "name",
            "is_active",
            "is_staff",
            "is_superuser",
            "last_login",
            "date_joined",
        )
        read_only_fields = ("id", "name", "is_staff", "is_superuser", "last_login", "date_joined")

    def get_name(self, user: User) -> str:
        return user.get_full_name() or user.username

    def validate_username(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Personnel code is required.")
        qs = User.objects.filter(username=value)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A user with this personnel code already exists.")
        return value

    def validate(self, attrs: dict) -> dict:
        request = self.context.get("request")
        actor = getattr(request, "user", None)

        if self.instance is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": "Password is required when creating a user."})

        if "password" in attrs:
            candidate = self.instance or User(
                username=attrs.get("username", ""),
                first_name=attrs.get("first_name", ""),
                last_name=attrs.get("last_name", ""),
            )
            password_validation.validate_password(attrs["password"], user=candidate)

        if actor and actor.is_authenticated and self.instance is not None and self.instance.pk == actor.pk:
            if attrs.get("is_active") is False:
                raise serializers.ValidationError({"is_active": "You cannot deactivate your own account."})

        return attrs

    def create(self, validated_data: dict) -> User:
        password = validated_data.pop("password")
        validated_data.setdefault("is_active", True)
        with transaction.atomic():
            # Every user created through the application is a full system administrator
            # with access to the entire UI and the Django admin site.
            return User.objects.create_superuser(
                password=password,
                is_staff=True,
                is_superuser=True,
                **validated_data,
            )

    def update(self, instance: User, validated_data: dict) -> User:
        password = validated_data.pop("password", None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.is_staff = True
            instance.is_superuser = True
            if password is not None:
                instance.set_password(password)
            instance.save()
        request = self.context.get("request")
        actor = getattr(request, "user", None)
        if (
            password is not None
            and request is not None
            and actor is not None
            and actor.is_authenticated
            and actor.pk == instance.pk
        ):
            django_request = getattr(request, "_request", request)
            if hasattr(django_request, "session"):
                update_session_auth_hash(django_request, instance)
        return instance
