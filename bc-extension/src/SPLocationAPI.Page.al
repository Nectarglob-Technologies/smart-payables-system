page 50131 "SP Location API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/locations
    // 1.3 (B3): locations with their GST state and registration, so the backend can check
    // that an invoice is billed to the GSTIN of the state the goods are delivered to.
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'location';
    EntitySetName = 'locations';
    SourceTable = "SP Location Buffer";
    ODataKeyFields = "Source System Id";
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            repeater(Records)
            {
                field(id; Rec."Source System Id") { }
                field(code; Rec."Code") { }
                field(name; Rec.Name) { }
                field(stateCode; Rec."State Code") { }
                field(gstRegistrationNo; Rec."GST Registration No.") { }
                field(lastModifiedDateTime; Rec."Last Modified") { }
            }
        }
    }

    trigger OnOpenPage()
    begin
        if Rec.IsEmpty() then
            LoadBuffer();
    end;

    local procedure LoadBuffer()
    var
        RecRef: RecordRef;
    begin
        RecRef.Open(Database::Location);
        if RecRef.FindSet() then
            repeat
                Rec.Init();
                Rec."Code" := CopyStr(FieldReader.GetText(RecRef, 'Code'), 1, MaxStrLen(Rec."Code"));
                Rec.Name := CopyStr(FieldReader.GetText(RecRef, 'Name'), 1, MaxStrLen(Rec.Name));
                // India fields: empty outside the India localization
                Rec."State Code" := CopyStr(FieldReader.GetText(RecRef, 'State Code'), 1, MaxStrLen(Rec."State Code"));
                Rec."GST Registration No." := CopyStr(FieldReader.GetText(RecRef, 'GST Registration No.'), 1, MaxStrLen(Rec."GST Registration No."));
                Rec."Source System Id" := RecRef.Field(RecRef.SystemIdNo()).Value();
                Rec."Last Modified" := RecRef.Field(RecRef.SystemModifiedAtNo()).Value();
                if Rec."Code" <> '' then
                    if Rec.Insert() then;
            until RecRef.Next() = 0;
        RecRef.Close();
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
}
