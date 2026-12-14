codeunit 50120 "SP Field Reader"
{
    // Reads fields and tables by NAME. The India GST fields (GST Registration No., P.A.N. No.,
    // HSN/SAC Code, ...) belong to Microsoft's India apps; reading them by name means this
    // extension needs no dependency on those apps. A missing field reads as empty text.
    // Field numbers are looked up once per session and cached.
    SingleInstance = true;

    var
        FieldNoCache: Dictionary of [Text, Integer];
        TableNoCache: Dictionary of [Text, Integer];

    procedure GetText(var RecRef: RecordRef; FieldName: Text): Text
    var
        FieldNo: Integer;
    begin
        FieldNo := FindFieldNo(RecRef, FieldName);
        if FieldNo = 0 then
            exit('');
        exit(Format(RecRef.Field(FieldNo).Value()));
    end;

    procedure FindFieldNo(var RecRef: RecordRef; FieldName: Text): Integer
    var
        CacheKey: Text;
        FieldNo: Integer;
    begin
        CacheKey := Format(RecRef.Number()) + '|' + FieldName;
        if FieldNoCache.Get(CacheKey, FieldNo) then
            exit(FieldNo);
        FieldNo := SearchFieldNo(RecRef, FieldName);
        FieldNoCache.Add(CacheKey, FieldNo);
        exit(FieldNo);
    end;

    procedure FindTableNo(TableName: Text): Integer
    var
        AllObjWithCaption: Record AllObjWithCaption;
        TableNo: Integer;
    begin
        if TableNoCache.Get(TableName, TableNo) then
            exit(TableNo);
        TableNo := 0;
        AllObjWithCaption.SetRange("Object Type", AllObjWithCaption."Object Type"::Table);
        AllObjWithCaption.SetRange("Object Name", TableName);
        if AllObjWithCaption.FindFirst() then
            TableNo := AllObjWithCaption."Object ID";
        TableNoCache.Add(TableName, TableNo);
        exit(TableNo);
    end;

    local procedure SearchFieldNo(var RecRef: RecordRef; FieldName: Text): Integer
    var
        FldRef: FieldRef;
        i: Integer;
    begin
        for i := 1 to RecRef.FieldCount() do begin
            FldRef := RecRef.FieldIndex(i);
            if FldRef.Name() = FieldName then
                exit(FldRef.Number());
        end;
        exit(0);
    end;
}
