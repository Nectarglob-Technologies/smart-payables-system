page 50121 "SP Vendor API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/vendors
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'vendor';
    EntitySetName = 'vendors';
    SourceTable = Vendor;
    ODataKeyFields = SystemId;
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
                field(id; Rec.SystemId) { }
                field(number; Rec."No.") { }
                field(displayName; Rec.Name) { }
                field(panNo; PanNo) { }
                field(gstRegistrationNo; GstRegistrationNo) { }
                field(gstVendorType; GstVendorType) { }
                field(stateCode; StateCode) { }
                field(email; Rec."E-Mail") { }
                field(phoneNumber; Rec."Phone No.") { }
                field(blocked; BlockedText) { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        RecRef: RecordRef;
    begin
        RecRef.GetTable(Rec);
        PanNo := FieldReader.GetText(RecRef, 'P.A.N. No.');
        GstRegistrationNo := FieldReader.GetText(RecRef, 'GST Registration No.');
        GstVendorType := FieldReader.GetText(RecRef, 'GST Vendor Type');
        StateCode := FieldReader.GetText(RecRef, 'State Code');
        BlockedText := Format(Rec.Blocked); // caption (" ", "Payment", "All"), not the OData-encoded name
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        PanNo: Text;
        GstRegistrationNo: Text;
        GstVendorType: Text;
        StateCode: Text;
        BlockedText: Text;
}
