codeunit 50123 "SP Field Writer"
{
    // 1.4 (B6a): sets India GST fields (GST Group Code, HSN/SAC Code) by NAME, with the
    // field's own validation, so this extension needs no dependency on the India apps.

    procedure ValidateText(var RecRef: RecordRef; FieldName: Text; Value: Text)
    var
        FldRef: FieldRef;
        FieldNo: Integer;
    begin
        FieldNo := FieldReader.FindFieldNo(RecRef, FieldName);
        if FieldNo = 0 then
            Error('Field "%1" not found on %2: is the India localization installed?', FieldName, RecRef.Caption());
        FldRef := RecRef.Field(FieldNo);
        FldRef.Validate(CopyStr(Value, 1, FldRef.Length()));
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
}
