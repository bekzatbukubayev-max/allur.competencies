from django import forms

from apps.core.models import User

from .models import REQUIRED_LEVEL_CHOICES, Competency, Milestone


class CompetencyForm(forms.ModelForm):
    class Meta:
        model = Competency
        fields = ["kind", "parent", "name", "code", "value", "description", "why", "indicators", "decisions", "order", "is_active"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "why": forms.Textarea(attrs={"rows": 2}),
            "indicators": forms.Textarea(attrs={"rows": 2}),
            "decisions": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = Competency.objects.filter(kind=Competency.Kind.CLUSTER)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = qs
        self.fields["parent"].help_text = "Компетенция или вложенный блок помещается внутрь блока."
        existing = {lv.level: lv for lv in self.instance.levels.all()} if self.instance.pk else {}
        for level, label in REQUIRED_LEVEL_CHOICES:
            cur = existing.get(level)
            self.fields[f"level_{level}"] = forms.CharField(
                label=f"Уровень {label}: что делает", required=False, initial=cur.description if cur else "",
                widget=forms.Textarea(attrs={"rows": 2}),
                help_text="Поведенческие индикаторы: что человек делает на этом уровне.",
            )
            self.fields[f"evidence_{level}"] = forms.CharField(
                label="Подтверждающий факт", required=False, initial=cur.evidence if cur else "",
                widget=forms.Textarea(attrs={"rows": 1}),
                help_text="Чем подтверждается: результат, документ, метрика.",
            )

    def clean(self):
        data = super().clean()
        parent = data.get("parent")
        if parent and self.instance.pk:
            node = parent
            while node is not None:
                if node.pk == self.instance.pk:
                    raise forms.ValidationError("Нельзя вложить блок сам в себя.")
                node = node.parent
        return data

    def level_items(self):
        return [(self[f"level_{lv}"], self[f"evidence_{lv}"]) for lv, _ in REQUIRED_LEVEL_CHOICES]


class MilestoneForm(forms.ModelForm):
    class Meta:
        model = Milestone
        fields = ["user", "competency", "target_level", "activity", "title", "description", "evidence", "weeks",
                  "due_date", "status"]
        widgets = {
            "due_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, users=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = users if users is not None else User.objects.filter(is_active=True)
        self.fields["competency"].queryset = Competency.objects.filter(kind=Competency.Kind.COMPETENCY, is_active=True)


class PromotionForm(forms.Form):
    justification = forms.CharField(
        label="Обоснование", widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Факты: проекты, результаты, наблюдаемое поведение, пройденные тесты.",
    )
