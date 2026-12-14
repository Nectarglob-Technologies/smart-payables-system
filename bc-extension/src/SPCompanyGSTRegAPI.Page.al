page 50120 "SP Company GST Reg. API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/companyGstRegistrations
    // The company's own GST registrations, read from the India app's "GST Registration Nos.".
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'companyGstRegistration';
    EntitySetName = 'companyGstRegistrations';
    SourceTable = "SP GST Registration Buffer";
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
                field(gstRegistrationNo; Rec."GST Registration No.") { }
                field(stateCode; Rec."State Code") { }
                field(gstStateCode; Rec."GST State Code") { }
                field(description; Rec.Description) { }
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
        TableNo: Integer;
    begin
        TableNo := FieldReader.FindTableNo('GST Registration Nos.');
        if TableNo = 0 then
            exit; // not the India localization: the API returns an empty list
        RecRef.Open(TableNo);
        if RecRef.FindSet() then
            repeat
                Rec.Init();
                Rec."GST Registration No." := CopyStr(FieldReader.GetText(RecRef, 'Code'), 1, MaxStrLen(Rec."GST Registration No."));
                Rec."State Code" := CopyStr(FieldReader.GetText(RecRef, 'State Code'), 1, MaxStrLen(Rec."State Code"));
                Rec."GST State Code" := CopyStr(Rec."GST Registration No.", 1, 2);
                Rec.Description := CopyStr(FieldReader.GetText(RecRef, 'Description'), 1, MaxStrLen(Rec.Description));
                Rec."Source System Id" := RecRef.Field(RecRef.SystemIdNo()).Value();
                Rec."Last Modified" := RecRef.Field(RecRef.SystemModifiedAtNo()).Value();
                if Rec."GST Registration No." <> '' then
                    if Rec.Insert() then;
            until RecRef.Next() = 0;
        RecRef.Close();
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
}
