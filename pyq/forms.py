from django import forms
from .models import MCQPaper

class PYQPaperUploadForm(forms.ModelForm):
    """
    Form tailored strictly for Official Previous Year Questions (PYQs).
    Enforces the presence of Exam Paper, Year, and the actual PDF file.
    """
    class Meta:
        model = MCQPaper
        fields = [
            'paper',
            'year',
            'date',
            'shift',
            'set_code',
            'pdf_file',
            'answer_key_file',
            'notes',
        ]
        widgets = {
            # Render a native browser date picker
            'date': forms.DateInput(attrs={'type': 'date'}),
            # Keep the notes box compact
            'notes': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Any specific instructions for the reviewer...'}),
            'shift': forms.TextInput(attrs={'placeholder': 'e.g., Morning, Shift 1'}),
            'set_code': forms.TextInput(attrs={'placeholder': 'e.g., Set A, Series C'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The model allows these to be blank (because of Mocks), 
        # but for a PYQ upload, they are absolutely mandatory.
        self.fields['paper'].required = True
        self.fields['year'].required = True
        self.fields['pdf_file'].required = True


class MockPaperUploadForm(forms.ModelForm):
    """
    Form tailored strictly for Coaching Institute Mock Tests.
    Enforces the presence of the Institute, Test Code, and the actual PDF file.
    """
    class Meta:
        model = MCQPaper
        fields = [
            'institute',
            'target_paper',
            'test_code',
            'test_name',
            'pdf_file',
            'answer_key_file',
            'notes',
        ]
        widgets = {
            'notes': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Any specific instructions for the reviewer...'}),
            'test_code': forms.TextInput(attrs={'placeholder': 'e.g., FLT-01, VSN-2026-T1'}),
            'test_name': forms.TextInput(attrs={'placeholder': 'e.g., Vision IAS Full Length Test 1'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Enforce Mock-specific mandatory fields
        self.fields['institute'].required = True
        self.fields['test_code'].required = True
        self.fields['pdf_file'].required = True