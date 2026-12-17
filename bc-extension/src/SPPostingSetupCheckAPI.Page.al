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
        CompanyInfo: Record "Company Information";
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

        // 1.5 (B6b): TDS, exchange rates
        if not CompanyInfo.Get() then
            CompanyInfo.Init();
        RecRef.GetTable(CompanyInfo);
        Add('tan', 'Company has a TAN (needed to deduct TDS)', FieldReader.GetText(RecRef, 'T.A.N. No.') <> '',
            'T.A.N. No. on Company Information: ' + FieldReader.GetText(RecRef, 'T.A.N. No.'));
        Add('tds_sections', 'TDS sections set up', ListCodes('TDS Section', 'Code') <> '',
            'TDS sections in BC: ' + ListCodes('TDS Section', 'Code'));
        Add('exchange_rates', 'Exchange rates for foreign-currency invoices', ExchangeRates() <> '',
            'Latest exchange rates: ' + ExchangeRates());
    end;

    local procedure ListCodes(TableName: Text; FieldName: Text): Text
    var
        RecRef: RecordRef;
        TableNo: Integer;
        FieldNo: Integer;
        Codes: Text;
    begin
        TableNo := FieldReader.FindTableNo(TableName);
        if TableNo = 0 then
            exit('');
        RecRef.Open(TableNo);
        FieldNo := FieldReader.FindFieldNo(RecRef, FieldName);
        if (FieldNo <> 0) and RecRef.FindSet() then
            repeat
                Codes += Format(RecRef.Field(FieldNo).Value()) + ' ';
            until RecRef.Next() = 0;
        RecRef.Close();
        exit(Codes);
    end;

    local procedure ExchangeRates(): Text
    var
        Currency: Record Currency;
        Rate: Record "Currency Exchange Rate";
        Rates: Text;
    begin
        // "USD 85.10 (2026-12-01)": INR per unit, the latest rate of each currency
        if Currency.FindSet() then
            repeat
                Rate.SetRange("Currency Code", Currency.Code);
                if Rate.FindLast() then
                    if Rate."Exchange Rate Amount" <> 0 then
                        Rates += StrSubstNo('%1 %2 (%3) ', Currency.Code,
                            Format(Round(Rate."Relational Exch. Rate Amount" / Rate."Exchange Rate Amount", 0.0001), 0, 9),
                            Format(Rate."Starting Date", 0, 9));
            until Currency.Next() = 0;
        exit(Rates);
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
