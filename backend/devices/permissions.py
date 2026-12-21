from rest_framework.permissions import DjangoModelPermissions


class ModelPermissions(DjangoModelPermissions):
    """Require Django's view permission for reads as well as write permissions."""

    perms_map = {
        **DjangoModelPermissions.perms_map,
        "GET": ["%(app_label)s.view_%(model_name)s"],
        "HEAD": ["%(app_label)s.view_%(model_name)s"],
    }


class TestRunPermissions(ModelPermissions):
    """Protect batch/device creation and signal trace access on TestRun endpoints."""

    def has_permission(self, request, view) -> bool:
        if not super().has_permission(request, view):
            return False
        if view.action == "create":
            return request.user.has_perms(("devices.add_measurementbatch", "devices.add_devicerun"))
        if view.action in ("signals", "signal_samples"):
            return request.user.has_perms(("devices.view_signaltrace", "devices.view_signaldefinition"))
        return True
