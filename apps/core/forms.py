from django import forms
from django.contrib.auth.password_validation import validate_password

from .models import Department, Position, Role, User
from .permissions import subtree_ids


class UserForm(forms.ModelForm):
    password = forms.CharField(
        label="Пароль", required=False, widget=forms.PasswordInput(render_value=False),
        help_text="Для нового пользователя обязателен. Для существующего — оставьте пустым, чтобы не менять.",
    )

    class Meta:
        model = User
        fields = [
            "username", "last_name", "first_name", "middle_name", "email",
            "role", "department", "position", "manager", "hired_at", "is_active",
        ]
        widgets = {"hired_at": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        if actor is not None and not actor.is_admin_role:
            self.fields["role"].choices = [c for c in Role.choices if c[0] != Role.ADMIN]
        self.fields["manager"].queryset = User.objects.filter(is_active=True).exclude(pk=self.instance.pk)
        self.fields["last_name"].required = True
        self.fields["first_name"].required = True

    def clean_role(self):
        role = self.cleaned_data["role"]
        if self.actor is not None and not self.actor.is_admin_role and role == Role.ADMIN:
            raise forms.ValidationError("Назначать администраторов может только администратор.")
        if self.actor is not None and not self.actor.is_admin_role and self.instance.pk and self.instance.role == Role.ADMIN:
            raise forms.ValidationError("Изменять администратора может только администратор.")
        return role

    def clean_password(self):
        pwd = self.cleaned_data.get("password")
        if not self.instance.pk and not pwd:
            raise forms.ValidationError("Задайте пароль для нового пользователя.")
        if pwd:
            validate_password(pwd, self.instance)
        return pwd

    def save(self, commit=True):
        user = super().save(commit=False)
        pwd = self.cleaned_data.get("password")
        if pwd:
            user.set_password(pwd)
        user.is_staff = user.role == Role.ADMIN or user.is_superuser
        if commit:
            user.save()
        return user


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["name", "kind", "parent", "head", "order"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["head"].queryset = User.objects.filter(is_active=True)
        if self.instance.pk:
            self.fields["parent"].queryset = Department.objects.exclude(id__in=subtree_ids([self.instance.pk]))


class PositionForm(forms.ModelForm):
    class Meta:
        model = Position
        fields = ["name", "department", "grade", "description", "next_positions"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "next_positions": forms.SelectMultiple(attrs={"size": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = Position.objects.order_by("name")
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        self.fields["next_positions"].queryset = qs
