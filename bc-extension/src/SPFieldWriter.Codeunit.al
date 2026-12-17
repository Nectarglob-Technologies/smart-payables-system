codeunit 50123 "SP Field Writer"
{
    // 1.4 (B6a): sets India fields (GST Group Code, HSN/SAC Code; from 1.5 also TDS Section
    // Code, Bill of Entry No./Date/Value, GST Assessable Value, Custom Duty Amount) by NAME,
    // with the field's own validation, so this extension needs no dependency on the India apps.

    procedure ValidateText(var RecRef: RecordRef; FieldName: Text; Value: Text)
    var
        FldRef: FieldRef;
    begin
        FldRef := RecRef.Field(RequireField(RecRef, FieldName));
        FldRef.Validate(CopyStr(Value, 1, FldRef.Length()));
    end;

    // 1.5 (B6b): a date or decimal field
    procedure ValidateValue(var RecRef: RecordRef; FieldName: Text; Value: Variant)
    var
        FldRef: FieldRef;
    begin
        FldRef := RecRef.Field(RequireField(RecRef, FieldName));
        FldRef.Validate(Value);
    end;

    // 1.5 (B6b): for a field some BC versions don't have: skipped when it isn't there
    procedure ValidateValueIfExists(var RecRef: RecordRef; FieldName: Text; Value: Variant): Boolean
    var
        FieldNo: Integer;
    begin
        FieldNo := FieldReader.FindFieldNo(RecRef, FieldName);
        if FieldNo = 0 then
            exit(false);
        RecRef.Field(FieldNo).Validate(Value);
        exit(true);
    end;

    local procedure RequireField(var RecRef: RecordRef; FieldName: Text): Integer
    var
        FieldNo: Integer;
    begin
        FieldNo := FieldReader.FindFieldNo(RecRef, FieldName);
        if FieldNo = 0 then
            Error('Field "%1" not found on %2: is the India localization installed?', FieldName, RecRef.Caption());
        exit(FieldNo);
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
}
