from __future__ import annotations

from rest_framework import serializers

from apps.identity.models import Branch, Department


class LoginRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    branch_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)


class SwitchContextSerializer(serializers.Serializer):
    branch_id = serializers.UUIDField()
    department_id = serializers.UUIDField()


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "code", "name", "timezone", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class DepartmentSerializer(serializers.ModelSerializer):
    branch_id = serializers.UUIDField(source="branch.id", read_only=True)

    class Meta:
        model = Department
        fields = ["id", "branch", "branch_id", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "branch_id", "created_at"]
