from devices.permissions import ModelPermissions


class AnalysisPermissions(ModelPermissions):
    """Apply existing model permissions to analysis and its source records."""

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if view.action == "create":
            return request.user.has_perms((
                "devices.view_testrun", "algorithms.view_sectionmodelconfig", "algorithms.view_analysisrun",
            ))
        if view.action == "windows":
            return request.user.has_perm("algorithms.view_windowresult")
        return True


class BatchAnalysisPermissions(ModelPermissions):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if not request.user.has_perm("devices.view_measurementbatch"):
            return False
        if view.action == "create":
            return request.user.has_perms((
                "algorithms.view_batchanalysisrun", "algorithms.view_batchanalysistask",
                "algorithms.add_analysisrun", "algorithms.view_analysisrun",
                "algorithms.view_sectionmodelconfig", "devices.view_testrun",
            ))
        if view.action in ("items", "serials"):
            return request.user.has_perm("algorithms.view_batchanalysistask")
        if view.action == "report":
            return request.user.has_perms((
                "algorithms.view_batchanalysistask", "algorithms.view_analysisrun", "algorithms.view_windowresult",
                "devices.view_testrun", "devices.view_signaltrace",
            ))
        return True
