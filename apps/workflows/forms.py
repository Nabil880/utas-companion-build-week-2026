from django import forms


class ArtifactUploadForm(forms.Form):
    """Form for uploading an artifact on a task (workflow-level)."""
    file = forms.FileField(
        label="File",
        help_text="Select a file to upload.",
    )
