from django import forms

from apps.matrix.models import Competency

from .models import Test


class TestForm(forms.ModelForm):
    class Meta:
        model = Test
        fields = ["title", "description", "competency", "level", "pass_percent", "time_limit_minutes", "max_attempts", "is_published"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["competency"].queryset = Competency.objects.filter(kind=Competency.Kind.COMPETENCY, is_active=True)

    def clean_pass_percent(self):
        v = self.cleaned_data["pass_percent"]
        if not 1 <= v <= 100:
            raise forms.ValidationError("От 1 до 100.")
        return v
