page 50133 "SP Posting Setup Check API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/postingSetupChecks
    // 1.4 (B6a): is this BC company ready for Smart Payables to create purchase invoices?
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'postingSetupCheck';
    EntitySetName = 'postingSetupChecks';
    SourceTable = "SP Setup Check Buffer";
    SourceTableTemporary = true;
    ODataKeyFields = "Check Id";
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
                field(id; Rec."Check Id") { }
                field(code; Rec."Check Code") { }
                field(title; Rec.Title) { }
                field(ok; Rec.OK) { }
                field(detail; Rec.Detail) { }
            }
        }
    }

    trigger OnOpenPage()
    begin
        if Rec.IsEmpty() then
            RunChecks();
    end;

    local procedure RunChecks()
    var
        GLSetup: Record "General Ledger Setup";
        PurchSetup: Record "Purchases & Payables Setup";
        ItemCharge: Record "Item Charge";
        Location: Record Location;
        PurchLine: Record "Purchase Line";
        RecRef: RecordRef;
        Missing: Text;
        Charges: Text;
    begin
        GLSetup.Get();
        Add('lcy_inr', 'Local currency is INR', GLSetup."LCY Code" = 'INR',
            'LCY Code in General Ledger Setup: ' + GLSetup."LCY Code");

        PurchSetup.Get();
        Missing := '';
        if PurchSetup."Invoice Nos." = '' then Missing += 'Invoice Nos. ';
        if PurchSetup."Posted Invoice Nos." = '' then Missing += 'Posted Invoice Nos. ';
        if PurchSetup."Credit Memo Nos." = '' then Missing += 'Credit Memo Nos. ';
        if PurchSetup."Posted Credit Memo Nos." = '' then Missing += 'Posted Credit Memo Nos. ';
        Add('number_series', 'Number series for purchase invoices and credit memos', Missing = '',
            'Missing in Purchases & Payables Setup: ' + Missing);

        RecRef.GetTable(PurchLine);
        Add('india_gst', 'India GST fields present (GST Group Code, HSN/SAC Code)',
            (FieldReader.FindFieldNo(RecRef, 'GST Group Code') <> 0) and (FieldReader.FindFieldNo(RecRef, 'HSN/SAC Code') <> 0),
            'The India localization adds them to purchase lines');

        Missing := '';
        if Location.FindSet() then
            repeat
                RecRef.GetTable(Location);
                if FieldReader.GetText(RecRef, 'GST Registration No.') = '' then
                    Missing += Location.Code + ' ';
            until Location.Next() = 0;
        Add('location_gst', 'Every location has a GST registration', Missing = '',
            'Locations without GST Registration No.: ' + Missing);

        Charges := '';
        if ItemCharge.FindSet() then
            repeat
                Charges += ItemCharge."No." + ' ';
            until ItemCharge.Next() = 0;
        Add('item_charges', 'Item charges (for freight spread over receipts)', Charges <> '',
            'Item charges in BC: ' + Charges);
    end;

    local procedure Add(CheckCode: Code[50]; CheckTitle: Text; IsOK: Boolean; CheckDetail: Text)
    begin
        EntryNo += 1;
        Rec.Init();
        Rec."Entry No." := EntryNo;
        Rec."Check Id" := CreateGuid();
        Rec."Check Code" := CheckCode;
        Rec.Title := CopyStr(CheckTitle, 1, MaxStrLen(Rec.Title));
        Rec.OK := IsOK;
        Rec.Detail := CopyStr(CheckDetail, 1, MaxStrLen(Rec.Detail));
        Rec.Insert();
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        EntryNo: Integer;
}
