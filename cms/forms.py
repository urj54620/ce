# cms/forms.py
from django import forms
from .models import RoleApplication, Role
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password



class RegisterForm(forms.ModelForm):
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput,
        validators=[validate_password],
    )

    password2 = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput,
    )

    class Meta:
        model = User
        fields = ["username", "email"]

    def clean(self):
        cleaned = super().clean()

        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")

        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("Passwords do not match")

        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])

        if commit:
            user.save()

        return user


class RoleApplicationForm(forms.ModelForm):
    class Meta:
        model = RoleApplication
        fields = [
            "requested_role",
            "full_name",
            "phone",
            "email",
            "bio",
            "city",
            "state",
            "country",
            "extra",
        ]

        widgets = {
            "requested_role": forms.Select(),
            "full_name": forms.TextInput(attrs={
                "placeholder": "Full Name"
            }),
            "phone": forms.TextInput(attrs={
                "placeholder": "+91XXXXXXXXXX"
            }),
            "email": forms.EmailInput(attrs={
                "placeholder": "email@example.com"
            }),
            "bio": forms.Textarea(attrs={
                "rows": 4,
                "placeholder": "Brief background, expertise, or motivation"
            }),
            "city": forms.TextInput(),
            "state": forms.TextInput(),
            "country": forms.TextInput(),
            "extra": forms.Textarea(attrs={
                "rows": 4,
                "placeholder": "Optional: links, certifications, experience details (JSON or text)"
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # show only active roles
        self.fields["requested_role"].queryset = Role.objects.filter(is_active=True)

        # apply consistent CSS styling to fields
        for field in self.fields.values():
            field.widget.attrs.update({
                "class": "form-input"
            })