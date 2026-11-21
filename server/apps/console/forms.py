from django import forms


class RosterImportForm(forms.Form):
    csv_file = forms.FileField()
    confirm = forms.BooleanField(required=False, initial=False)

    def clean_csv_file(self):
        upload = self.cleaned_data["csv_file"]
        try:
            content = upload.read().decode("utf-8")
        except UnicodeDecodeError as e:
            raise forms.ValidationError("名册 CSV 必须使用 UTF-8 编码") from e
        return content


class NoticeActionForm(forms.Form):
    action = forms.ChoiceField(choices=[("publish", "publish"), ("revise", "revise"), ("cancel", "cancel"), ("remind", "remind"), ("close", "close")])
    expected_revision = forms.IntegerField(min_value=1, required=False)
    operation_key = forms.CharField(max_length=64, required=False)
    title = forms.CharField(max_length=255, required=False)
    audience_type = forms.ChoiceField(choices=[("group", "小组"), ("class", "全班")], required=False)
    audience_label = forms.CharField(max_length=64, required=False)
    due_at = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    remind_before_minutes = forms.IntegerField(min_value=0, max_value=1440, required=False)


class ManualMarkForm(forms.Form):
    assignment_id = forms.UUIDField()
    mark = forms.ChoiceField(choices=[("done", "完成"), ("ack", "确认"), ("reset", "重置")])
