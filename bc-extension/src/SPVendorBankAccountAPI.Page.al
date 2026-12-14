page 50122 "SP Vendor Bank Account API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/vendorBankAccounts
    // The backend stores only a fingerprint and the last 4 digits of the account number.
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'vendorBankAccount';
    EntitySetName = 'vendorBankAccounts';
    SourceTable = "Vendor Bank Account";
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
                field(vendorNumber; Rec."Vendor No.") { }
                field(code; Rec.Code) { }
                field(name; Rec.Name) { }
                field(bankAccountNo; Rec."Bank Account No.") { }
                field(ifscCode; IfscCode) { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        RecRef: RecordRef;
    begin
        // A dedicated IFSC field if this version has one, else "Bank Branch No." (used by the test data).
        RecRef.GetTable(Rec);
        IfscCode := FieldReader.GetText(RecRef, 'IFSC Code');
        if IfscCode = '' then
            IfscCode := Rec."Bank Branch No.";
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        IfscCode: Text;
}
