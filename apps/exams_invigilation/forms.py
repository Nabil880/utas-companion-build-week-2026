from django import forms


class InvigilationPdfUploadForm(forms.Form):
    source_pdf = forms.FileField(
        label="Official invigilation duty PDF",
        widget=forms.ClearableFileInput(attrs={"class": "form__input", "accept": ".pdf,application/pdf"}),
    )
