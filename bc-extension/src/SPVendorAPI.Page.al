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
                // B0: MSME and e-invoicing (fields added to the vendor card by this extension)
                field(msmeCategory; MsmeCategory) { }
                field(udyamNo; Rec."SP Udyam No.") { }
                field(msmeActivity; MsmeActivity) { }
                field(msmeWrittenAgreement; Rec."SP MSME Written Agreement") { }
                field(eInvoiceApplicable; Rec."SP E-Invoice Applicable") { }
                field(paymentTermsCode; Rec."Payment Terms Code") { }
                field(paymentTermsDays; PaymentTermsDays) { }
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
        MsmeCategory := Format(Rec."SP MSME Category"); // "None", "Micro", "Small", "Medium"
        MsmeActivity := Format(Rec."SP MSME Activity"); // " ", "Manufacturing", "Services", "Trading"
        PaymentTermsDays := TermsDays(Rec."Payment Terms Code");
    end;

    local procedure TermsDays(TermsCode: Code[10]): Integer
    var
        PaymentTerms: Record "Payment Terms";
    begin
        // Days from the invoice date to the due date, e.g. 30 for "30D" (0 = not set).
        if (TermsCode = '') or not PaymentTerms.Get(TermsCode) then
            exit(0);
        if Format(PaymentTerms."Due Date Calculation") = '' then
            exit(0);
        exit(CalcDate(PaymentTerms."Due Date Calculation", WorkDate()) - WorkDate());
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        PanNo: Text;
        GstRegistrationNo: Text;
        GstVendorType: Text;
        StateCode: Text;
        BlockedText: Text;
        MsmeCategory: Text;
        MsmeActivity: Text;
        PaymentTermsDays: Integer;
}
