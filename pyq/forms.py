from django import forms

from exams.models import Paper
from .models import MCQPaper, Institute


BASE_INPUT_CLASS = (
    "w-full rounded-xl border border-slate-300 bg-white px-3 py-2 "
    "text-sm text-slate-700 shadow-sm outline-none "
    "focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
)


class StyledModelForm(forms.ModelForm):
    """
    Base form to apply common Tailwind classes.
    """

    def apply_common_styles(self):
        for field in self.fields.values():
            existing = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{existing} {BASE_INPUT_CLASS}".strip()

            if isinstance(field.widget, forms.Textarea):
                field.widget.attrs.setdefault("rows", 3)


class PYQPaperUploadForm(StyledModelForm):
    class Meta:
        model = MCQPaper
        fields = [
            "exam",
            
            
            "year",
            "shift",
            "set_code",
            "pdf_file",
            "total_questions_declared",
            "notes",
        ]
        widgets = {
            "year": forms.NumberInput(attrs={"placeholder": "Year"}),
            "shift": forms.TextInput(attrs={"placeholder": "Shift (optional)"}),
            "set_code": forms.TextInput(attrs={"placeholder": "Set code (optional)"}),
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": "Optional notes"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.apply_common_styles()

        

 

  
       

     


class MockPaperUploadForm(StyledModelForm):
    class Meta:
        model = MCQPaper
        fields = [
            "institute",
            "target_exam",
            "target_paper",
            "target_year",
            "test_code",
            "test_name",
            "pdf_file",
            "total_questions_declared",
            "notes",
        ]
        widgets = {
            "target_year": forms.NumberInput(attrs={"placeholder": "Target year (optional)"}),
            "test_code": forms.TextInput(attrs={"placeholder": "Test code"}),
            "test_name": forms.TextInput(attrs={"placeholder": "Test name (optional)"}),
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": "Optional notes"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.apply_common_styles()

        self.fields["institute"].empty_label = "Select institute"
        self.fields["target_exam"].empty_label = "Select target exam"
        self.fields["target_paper"].empty_label = "Select target paper"

        self.fields["institute"].queryset = Institute.objects.filter(is_active=True).order_by("name")
        self.fields["target_paper"].queryset = Paper.objects.none()

        target_exam_id = None

        if self.data.get("target_exam"):
            target_exam_id = self.data.get("target_exam")
        elif self.instance.pk and self.instance.target_exam_id:
            target_exam_id = self.instance.target_exam_id

        if target_exam_id:
            self.fields["target_paper"].queryset = Paper.objects.filter(
                exam_id=target_exam_id
            ).order_by("name")

    def clean(self):
        cleaned = super().clean()

        institute = cleaned.get("institute")
        target_exam = cleaned.get("target_exam")
        target_paper = cleaned.get("target_paper")
        test_code = cleaned.get("test_code")

        if not institute:
            self.add_error("institute", "Institute is required.")

        if not test_code:
            self.add_error("test_code", "Test code is required.")

        if target_exam and target_paper and target_paper.exam_id != target_exam.id:
            self.add_error(
                "target_paper",
                "Selected target paper does not belong to the chosen target exam.",
            )

        return cleaned