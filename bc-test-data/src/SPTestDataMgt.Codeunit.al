codeunit 50100 "SP Test Data Mgt."
{
    // Creates the Smart Payables test scenarios in the CURRENT company.
    // Run it from page "Smart Payables Test Data". Sandbox only: it refuses to run in production.
    //
    // The India GST fields (GST Registration No., State Code, HSN/SAC Code, ...) belong to the
    // India localization apps. To avoid a compile-time dependency on those apps, they are set by
    // field NAME at runtime. A name that doesn't exist in your version is reported, not fatal.

    var
        Log: TextBuilder;
        Warnings: Integer;
        TemplateVendor: Record Vendor;
        TemplateItem: Record Item;
        // ---- Codes from docs\bc_gst_setup_checklist.md: edit here if your sandbox uses others ----
        StateGujaratTxt: Label 'GJ', Locked = true;
        StateMaharashtraTxt: Label 'MH', Locked = true;
        StateKarnatakaTxt: Label 'KA', Locked = true;
        GstGroupGoodsTxt: Label 'SP-G18', Locked = true;
        GstGroupServicesTxt: Label 'SP-S18', Locked = true;
        GstGroupFivePctTxt: Label 'SP-G5', Locked = true; // 1.1: cartons at 5% (optional)
        OrderTagPrefixTxt: Label 'SP-TEST-', Locked = true;
        FreightAccountTxt: Label 'SP-FREIGHT', Locked = true; // 1.2: created by "Prepare setup"
        LocationTxt: Label 'PUNE', Locked = true; // 1.3: the company's Pune plant (state MH): GST needs it
        CompanyGstinTxt: Label '27AABCS1234K1ZG', Locked = true;
        InvoiceGTxt: Label 'SP-TEST-G-INV', Locked = true;

    procedure CheckPrerequisites(): Text
    begin
        StartLog();
        EnsureNotProduction();
        AddLine('Checking prerequisites in company ' + CompanyName() + ':');

        CheckUnitOfMeasure('KG');
        CheckUnitOfMeasure('PCS');
        CheckUnitOfMeasure('HOUR');

        CheckRecordByName('State', 'Code', StateGujaratTxt, '', '');
        CheckRecordByName('State', 'Code', StateMaharashtraTxt, '', '');
        CheckRecordByName('State', 'Code', StateKarnatakaTxt, '', '');

        CheckRecordByName('GST Group', 'Code', GstGroupGoodsTxt, '', '');
        CheckRecordByName('GST Group', 'Code', GstGroupServicesTxt, '', '');
        CheckRecordByName('HSN/SAC', 'GST Group Code', GstGroupGoodsTxt, 'Code', '7214');
        CheckRecordByName('HSN/SAC', 'GST Group Code', GstGroupGoodsTxt, 'Code', '7208');
        CheckRecordByName('HSN/SAC', 'GST Group Code', GstGroupGoodsTxt, 'Code', '7318');
        CheckRecordByName('HSN/SAC', 'GST Group Code', GstGroupServicesTxt, 'Code', '998313');
        // 1.1 (optional: without them the item/line is created without the GST group/HSN)
        CheckOptional('GST Group ' + GstGroupFivePctTxt + ' with HSN 481910 (cartons, 5%)', HsnExists(GstGroupFivePctTxt, '481910'));
        CheckOptional('HSN/SAC 996511 in group ' + GstGroupServicesTxt + ' (freight line)', HsnExists(GstGroupServicesTxt, '996511'));
        CheckOptional('a G/L account for freight (name contains "freight")', FindFreightAccount() <> '');
        CheckOptional('purchase order numbers can be typed (PO-1001 ... PO-1010)', OrderSeriesAllowsManual());
        CheckLocation();

        CheckCompanyGstin();
        CheckManualNumbers();

        if FindTemplates() then
            AddLine(StrSubstNo('OK  posting groups will be copied from vendor %1 and item %2', TemplateVendor."No.", TemplateItem."No."));

        AddLine('');
        if Warnings = 0 then
            AddLine('All prerequisites found. You can run "Create test data".')
        else
            AddLine(StrSubstNo('%1 problem(s) found. Run "Prepare setup" first; fix what is left by hand (docs\bc_gst_setup_checklist.md), then check again.', Warnings));
        exit(Log.ToText());
    end;

    // 1.2: creates the setup that "Check prerequisites" lists, where code can do it safely.
    // Sandbox only. Only adds what is missing; never changes an existing record, except that it
    // turns on "Manual Nos." on the vendor, item and purchase order number series.
    // GST tax rates are NOT created here (see docs\bc_test_data.md, "Manual: GST rates").
    procedure PrepareSetup(): Text
    begin
        StartLog();
        EnsureNotProduction();
        AddLine('Preparing setup in company ' + CompanyName() + ':');

        EnsureUnitOfMeasure('KG', 'Kilogram');
        EnsureUnitOfMeasure('PCS', 'Pieces');
        EnsureUnitOfMeasure('HOUR', 'Hour');

        EnsureManualNumbers();

        EnsureGstGroup(GstGroupGoodsTxt, 'Goods', 'Smart Payables test goods 18%');
        EnsureGstGroup(GstGroupServicesTxt, 'Service', 'Smart Payables test services 18%');
        EnsureGstGroup(GstGroupFivePctTxt, 'Goods', 'Smart Payables test goods 5%');
        EnsureHsn(GstGroupGoodsTxt, '7214', 'HSN', 'Bars and rods of iron or non-alloy steel');
        EnsureHsn(GstGroupGoodsTxt, '7208', 'HSN', 'Flat-rolled products of iron or steel');
        EnsureHsn(GstGroupGoodsTxt, '7318', 'HSN', 'Screws, bolts, nuts');
        EnsureHsn(GstGroupServicesTxt, '998313', 'SAC', 'IT consulting and support services');
        EnsureHsn(GstGroupFivePctTxt, '481910', 'HSN', 'Cartons of corrugated paper');
        EnsureHsn(GstGroupServicesTxt, '996511', 'SAC', 'Road transport of goods');

        EnsureFreightAccount();
        EnsureLocation();

        AddLine('');
        AddLine('Still manual: GST rates for the new combinations (see docs\bc_test_data.md):');
        AddLine('    SP-G5 / 481910, supplier state GJ -> MH: IGST 5%');
        AddLine('    SP-S18 / 996511, supplier state GJ -> MH: IGST 18%');
        AddLine('Then run "Check prerequisites" and "Create test data".');
        if Warnings > 0 then
            AddLine(StrSubstNo('%1 item(s) could not be set up by code: do them by hand (lines starting with !!).', Warnings));
        exit(Log.ToText());
    end;

    procedure CreateTestData(): Text
    begin
        StartLog();
        EnsureNotProduction();
        if not FindTemplates() then
            Error('No existing vendor or item to copy posting groups from. Run "Check prerequisites" first.');
        AddLine('Creating Smart Payables test data in company ' + CompanyName() + ':');

        // Vendors (fictional; GSTINs have valid check digits but must never be sent to a live GST lookup)
        CreateVendor('SP-V001', 'Apex Steel Supplies', 'Ahmedabad', StateGujaratTxt, 'AAACA5678M', '24AAACA5678M1ZD');
        CreateVendor('SP-V002', 'Pune Fasteners Pvt Ltd', 'Pune', StateMaharashtraTxt, 'AADCP4321Q', '27AADCP4321Q1Z3');
        CreateVendor('SP-V003', 'Bright IT Services Pvt Ltd', 'Bengaluru', StateKarnatakaTxt, 'AAFCB8765R', '29AAFCB8765R1ZL');
        // 1.1: the vendors added to the fake BC in A3-A8
        CreateVendor('SP-V004', 'Shree Packaging Industries', 'Vapi', StateGujaratTxt, 'AAKCS1357P', '24AAKCS1357P1ZV');
        CreateVendor('SP-V005', 'Deccan Traders', 'Pune', StateMaharashtraTxt, 'AAHFD2468L', '27AAHFD2468L1Z3');

        // 1.1: e-mail, payment terms and MSME details (MSME fields come from the connector 1.1;
        // set by name, so this app doesn't depend on it)
        UpdateVendor('SP-V001', 'accounts@apexsteel.example', 60, '', '', '', false);
        UpdateVendor('SP-V002', 'billing@punefasteners.example', 30, '', '', '', false);
        UpdateVendor('SP-V003', 'finance@brightit.example', 30, 'Small', 'UDYAM-KA-03-0067890', 'Services', true);
        UpdateVendor('SP-V004', 'sales@shreepack.example', 30, 'Micro', 'UDYAM-GJ-01-0012345', 'Manufacturing', true);
        UpdateVendor('SP-V005', 'accounts@deccantraders.example', 45, 'Micro', 'UDYAM-MH-26-0011122', 'Trading', true);

        // Verified bank accounts (fictional numbers; "SPTB" = Smart Payables Test Bank)
        CreateBankAccount('SP-V001', 'MAIN', 'Apex Steel - Test Bank', '50100012349087', 'SPTB0000101');
        CreateBankAccount('SP-V002', 'MAIN', 'Pune Fasteners - Test Bank', '000405012345', 'SPTB0000202');
        CreateBankAccount('SP-V003', 'MAIN', 'Bright IT - Test Bank', '30123456789', 'SPTB0000303');
        CreateBankAccount('SP-V004', 'MAIN', 'Shree Packaging - Test Bank', '20987654321100', 'SPTB0000404');
        CreateBankAccount('SP-V005', 'MAIN', 'Deccan Traders - Test Bank', '112233445566', 'SPTB0000505');

        // Items
        CreateItem('SP-ROD12', 'MS steel rod 12mm', 'KG', false, GstGroupGoodsTxt, '7214');
        CreateItem('SP-PLATE5', 'Steel plate 5mm', 'PCS', false, GstGroupGoodsTxt, '7208');
        CreateItem('SP-BOLT10', 'Hex bolt M10', 'PCS', false, GstGroupGoodsTxt, '7318');
        CreateItem('SP-ITSUP', 'IT support services', 'HOUR', true, GstGroupServicesTxt, '998313');
        CreateItem('SP-NUT10', 'Hex nut M10', 'PCS', false, GstGroupGoodsTxt, '7318');
        CreateItem('SP-CARTON', 'Corrugated carton 5-ply', 'PCS', false, GstGroupFivePctTxt, '481910');

        CreateScenarios();

        AddLine('');
        ListOrders();
        AddLine('');
        if Warnings = 0 then
            AddLine('Done, no warnings.')
        else
            AddLine(StrSubstNo('Done with %1 warning(s): send this text to the Smart Payables team.', Warnings));
        exit(Log.ToText());
    end;

    // 1.3: deletes the test orders A-F and H-J (receipts are undone first) and creates them again
    // on location PUNE, so BC calculates GST. Scenario G stays: its invoice is already posted.
    // Order numbers become PO-1001 ... PO-1010, as in the fake BC.
    procedure RedoTestOrders(): Text
    var
        PurchaseHeader: Record "Purchase Header";
        Location: Record Location;
        Scenarios: List of [Text];
        Scenario: Text;
    begin
        StartLog();
        EnsureNotProduction();
        if not Location.Get(LocationTxt) then
            Error('Location %1 does not exist yet. Run "Prepare setup" first.', LocationTxt);
        if not FindTemplates() then
            Error('No existing vendor or item to copy posting groups from. Run "Check prerequisites" first.');
        AddLine('Redoing the test orders on location ' + LocationTxt + ' in company ' + CompanyName() + ':');
        Scenarios.AddRange('A', 'B', 'C', 'D', 'E', 'F', 'H', 'I', 'J');
        foreach Scenario in Scenarios do
            if FindOrder(Scenario, PurchaseHeader) then
                if PurchaseHeader."Location Code" = LocationTxt then
                    AddLine('--  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' is already on ' + LocationTxt)
                else begin
                    Commit();
                    if Codeunit.Run(Codeunit::"SP Test Order Reset", PurchaseHeader) then
                        AddLine('OK  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' removed (receipts undone)')
                    else
                        AddWarning('scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' could not be removed: ' + GetLastErrorText());
                end;
        Commit();
        AddLine('');
        CreateScenarios();
        AddLine('');
        ListOrders();
        AddLine('');
        if Warnings = 0 then
            AddLine('Done, no warnings. Check GST: open PO-1006, Statistics, GST Amount 2,160.')
        else
            AddLine(StrSubstNo('Done with %1 warning(s): send this text to the Smart Payables team.', Warnings));
        exit(Log.ToText());
    end;

    // The scenarios A-J, the same as the fake BC (numbers PO-1001 ... PO-1010 when the series
    // allows typed numbers). Each receipt is committed on its own: if one posting fails, the
    // others still go through and the reason is listed.
    local procedure CreateScenarios()
    var
        PurchaseHeader: Record "Purchase Header";
    begin
        Commit();
        // Scenario A: the worked example. Rod arrives in two deliveries, 10 plates never arrive.
        if CreateOrderNo('A', 'SP-V001', 'PO-1001', 20261101D, PurchaseHeader) then begin
            AddOrderLine(PurchaseHeader, 10000, 'SP-ROD12', 1000, 60);
            AddOrderLine(PurchaseHeader, 20000, 'SP-PLATE5', 50, 1200);
        end;
        PostReceiptOn('A', 'DC-501', 600, 40, 20261108D);
        PostReceiptOn('A', 'DC-502', 400, 0, 20261110D);

        // Scenarios B + C: two POs for the same item, both fully received (one invoice will cover both).
        if CreateOrderNo('B', 'SP-V002', 'PO-1002', 20261102D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-BOLT10', 500, 12);
        PostReceiptOn('B', 'DC-611', 500, 0, 20261109D);
        if CreateOrderNo('C', 'SP-V002', 'PO-1003', 20261103D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-BOLT10', 300, 12);
        PostReceiptOn('C', 'DC-612', 300, 0, 20261111D);

        // Scenario D: a service PO with no receipt (two-way matching).
        if CreateOrderNo('D', 'SP-V003', 'PO-1004', 20261104D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-ITSUP', 40, 1500);

        // Scenarios E-J (1.1)
        if CreateOrderNo('E', 'SP-V001', 'PO-1005', 20261105D, PurchaseHeader) then begin
            AddOrderLine(PurchaseHeader, 10000, 'SP-ROD12', 200, 60);
            AddGLLine(PurchaseHeader, 20000, 'Freight charges', 1, 2500);
        end;
        PostReceiptOn('E', 'DC-801', 200, 1, 20261112D);
        if CreateOrderNo('F', 'SP-V002', 'PO-1006', 20261106D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-BOLT10', 1000, 12);
        PostReceiptOn('F', 'DC-802', 1000, 0, 20261113D);
        if GInvoiced() then
            AddLine('--  scenario G: already invoiced in BC (' + InvoiceGTxt + ')')
        else begin
            if CreateOrderNo('G', 'SP-V002', 'PO-1007', 20261107D, PurchaseHeader) then
                AddOrderLine(PurchaseHeader, 10000, 'SP-NUT10', 500, 5);
            PostReceiptOn('G', 'DC-803', 500, 0, 20261114D);
            PostInvoiceG();
        end;
        if CreateOrderNo('H', 'SP-V004', 'PO-1008', 20261108D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-CARTON', 2000, 18);
        PostReceiptOn('H', 'DC-804', 2000, 0, 20261115D);
        if CreateOrderNo('I', 'SP-V005', 'PO-1009', 20261109D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-PLATE5', 20, 1150);
        PostReceiptOn('I', 'DC-805', 20, 0, 20261116D);
        if CreateOrderNo('J', 'SP-V001', 'PO-1010', 20261110D, PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-ROD12', 15000, 62);
        PostReceiptOn('J', 'DC-806', 15000, 0, 20261117D);
    end;

    // ---------------------------------------------------------------- creation

    local procedure CreateVendor(No: Code[20]; VendorName: Text[100]; CityName: Text[30]; StateCode: Text; Pan: Text; Gstin: Text)
    var
        Vendor: Record Vendor;
        RecRef: RecordRef;
    begin
        if Vendor.Get(No) then begin
            AddLine('--  vendor ' + No + ' already exists');
            exit;
        end;
        Vendor.Init();
        Vendor."No." := No;
        Vendor.Insert(true);
        Vendor.Validate(Name, VendorName);
        Vendor.City := CityName;
        Vendor.Validate("Gen. Bus. Posting Group", TemplateVendor."Gen. Bus. Posting Group");
        Vendor.Validate("Vendor Posting Group", TemplateVendor."Vendor Posting Group");
        if TemplateVendor."VAT Bus. Posting Group" <> '' then
            Vendor.Validate("VAT Bus. Posting Group", TemplateVendor."VAT Bus. Posting Group");
        if TemplateVendor."Payment Terms Code" <> '' then
            Vendor.Validate("Payment Terms Code", TemplateVendor."Payment Terms Code");
        Vendor.Modify(true);

        // India fields, in the order BC validates them: state and PAN, then the GSTIN, then the
        // vendor type (India GST 29.x: "Registered" needs the GSTIN or ARN to be filled already).
        RecRef.GetTable(Vendor);
        SetFieldByName(RecRef, 'State Code', StateCode, false);
        SetFieldByName(RecRef, 'P.A.N. No.', Pan, false);
        SetFieldByName(RecRef, 'GST Registration No.', Gstin, false);
        SetFieldByName(RecRef, 'GST Vendor Type', 'Registered', false);
        RecRef.Modify(true);
        AddLine('OK  vendor ' + No + ' ' + VendorName + ' (' + Gstin + ')');
    end;

    local procedure CreateBankAccount(VendorNo: Code[20]; BankCode: Code[20]; BankName: Text[100]; AccountNo: Text[30]; Ifsc: Text[20])
    var
        VendorBankAccount: Record "Vendor Bank Account";
        RecRef: RecordRef;
    begin
        if VendorBankAccount.Get(VendorNo, BankCode) then begin
            AddLine('--  bank account ' + VendorNo + '/' + BankCode + ' already exists');
            exit;
        end;
        VendorBankAccount.Init();
        VendorBankAccount."Vendor No." := VendorNo;
        VendorBankAccount.Code := BankCode;
        VendorBankAccount.Insert(true);
        VendorBankAccount.Validate(Name, BankName);
        VendorBankAccount."Bank Account No." := AccountNo;
        VendorBankAccount."Bank Branch No." := Ifsc;
        VendorBankAccount.Modify(true);
        // Some versions have a dedicated IFSC field: fill it too if present (silently skipped if not).
        RecRef.GetTable(VendorBankAccount);
        if SetFieldByName(RecRef, 'IFSC Code', Ifsc, true) then
            RecRef.Modify(true);
        AddLine('OK  bank account ' + VendorNo + '/' + BankCode + ' ending ' + CopyStr(AccountNo, StrLen(AccountNo) - 3));
    end;

    local procedure CreateItem(No: Code[20]; ItemDescription: Text[100]; UnitOfMeasureCode: Code[10]; IsService: Boolean; GstGroup: Text; HsnSac: Text)
    var
        Item: Record Item;
        ItemUnitOfMeasure: Record "Item Unit of Measure";
        RecRef: RecordRef;
    begin
        if Item.Get(No) then begin
            AddLine('--  item ' + No + ' already exists');
            exit;
        end;
        Item.Init();
        Item."No." := No;
        Item.Insert(true);
        Item.Validate(Description, ItemDescription);
        if IsService then
            Item.Validate(Type, Item.Type::Service)
        else
            Item.Validate(Type, Item.Type::Inventory);

        if not ItemUnitOfMeasure.Get(No, UnitOfMeasureCode) then begin
            ItemUnitOfMeasure.Init();
            ItemUnitOfMeasure."Item No." := No;
            ItemUnitOfMeasure.Code := UnitOfMeasureCode;
            ItemUnitOfMeasure."Qty. per Unit of Measure" := 1;
            ItemUnitOfMeasure.Insert(true);
        end;
        Item.Validate("Base Unit of Measure", UnitOfMeasureCode);
        Item.Validate("Gen. Prod. Posting Group", TemplateItem."Gen. Prod. Posting Group");
        if not IsService then
            Item.Validate("Inventory Posting Group", TemplateItem."Inventory Posting Group");
        if TemplateItem."VAT Prod. Posting Group" <> '' then
            Item.Validate("VAT Prod. Posting Group", TemplateItem."VAT Prod. Posting Group");
        Item.Modify(true);

        RecRef.GetTable(Item);
        if (GstGroup = GstGroupFivePctTxt) and not HsnExists(GstGroup, HsnSac) then begin
            AddLine('--  item ' + No + ': GST group ' + GstGroup + ' / HSN ' + HsnSac + ' not set up, left empty');
            GstGroup := '';
        end;
        if GstGroup <> '' then begin
            SetFieldByName(RecRef, 'GST Group Code', GstGroup, false);
            SetFieldByName(RecRef, 'HSN/SAC Code', HsnSac, false);
        end;
        SetFieldByName(RecRef, 'GST Credit', 'Availment', false);
        RecRef.Modify(true);
        AddLine('OK  item ' + No + ' ' + ItemDescription + ' (HSN/SAC ' + HsnSac + ')');
    end;

    local procedure AddOrderLine(PurchaseHeader: Record "Purchase Header"; LineNo: Integer; ItemNo: Code[20]; Qty: Decimal; UnitCost: Decimal)
    var
        PurchaseLine: Record "Purchase Line";
    begin
        PurchaseLine.Init();
        PurchaseLine."Document Type" := PurchaseHeader."Document Type";
        PurchaseLine."Document No." := PurchaseHeader."No.";
        PurchaseLine."Line No." := LineNo;
        PurchaseLine.Validate(Type, PurchaseLine.Type::Item);
        PurchaseLine.Validate("No.", ItemNo);
        PurchaseLine.Validate(Quantity, Qty);
        PurchaseLine.Validate("Direct Unit Cost", UnitCost);
        PurchaseLine.Insert(true);
    end;

    local procedure SetQtyToReceive(PurchaseHeader: Record "Purchase Header"; LineNo: Integer; Qty: Decimal)
    var
        PurchaseLine: Record "Purchase Line";
    begin
        if not PurchaseLine.Get(PurchaseHeader."Document Type", PurchaseHeader."No.", LineNo) then
            exit;
        PurchaseLine.Validate("Qty. to Receive", Qty);
        PurchaseLine.Modify(true);
    end;

    local procedure FindOrder(Scenario: Text; var PurchaseHeader: Record "Purchase Header"): Boolean
    begin
        PurchaseHeader.Reset();
        PurchaseHeader.SetRange("Document Type", PurchaseHeader."Document Type"::Order);
        PurchaseHeader.SetRange("Vendor Order No.", OrderTagPrefixTxt + Scenario);
        exit(PurchaseHeader.FindFirst());
    end;

    local procedure ListOrders()
    var
        PurchaseHeader: Record "Purchase Header";
    begin
        AddLine('Test orders (BC number = scenario):');
        PurchaseHeader.SetRange("Document Type", PurchaseHeader."Document Type"::Order);
        PurchaseHeader.SetFilter("Vendor Order No.", OrderTagPrefixTxt + '*');
        if PurchaseHeader.FindSet() then
            repeat
                AddLine('    ' + PurchaseHeader."No." + ' = ' + PurchaseHeader."Vendor Order No.");
            until PurchaseHeader.Next() = 0;
    end;

    // ---------------------------------------------------------------- 1.1 additions

    local procedure UpdateVendor(No: Code[20]; Email: Text[80]; TermsDays: Integer; MsmeCategory: Text; UdyamNo: Text; Activity: Text; WrittenAgreement: Boolean)
    var
        Vendor: Record Vendor;
        RecRef: RecordRef;
    begin
        if not Vendor.Get(No) then
            exit;
        Vendor."E-Mail" := Email;
        Vendor.Validate("Payment Terms Code", EnsurePaymentTerms(TermsDays));
        Vendor.Modify(true);
        if MsmeCategory = '' then begin
            AddLine(StrSubstNo('OK  vendor %1: e-mail, %2 days payment terms', No, TermsDays));
            exit;
        end;
        RecRef.GetTable(Vendor);
        if not SetFieldByName(RecRef, 'SP MSME Category', MsmeCategory, false) then begin
            AddWarning('MSME fields not found: publish the Smart Payables Connector 1.1 first, then run again');
            exit;
        end;
        SetFieldByName(RecRef, 'SP Udyam No.', UdyamNo, false);
        SetFieldByName(RecRef, 'SP MSME Activity', Activity, false);
        SetBooleanByName(RecRef, 'SP MSME Written Agreement', WrittenAgreement);
        RecRef.Modify(true);
        AddLine(StrSubstNo('OK  vendor %1: %2 / %3, %4 days payment terms', No, MsmeCategory, Activity, TermsDays));
    end;

    local procedure SetBooleanByName(var RecRef: RecordRef; FieldName: Text; Value: Boolean)
    var
        FldRef: FieldRef;
    begin
        if FindFieldByName(RecRef, FieldName, FldRef) then
            FldRef.Validate(Value);
    end;

    local procedure EnsurePaymentTerms(Days: Integer): Code[10]
    var
        PaymentTerms: Record "Payment Terms";
        TermsCode: Code[10];
    begin
        TermsCode := CopyStr(Format(Days) + 'D', 1, 10);
        if not PaymentTerms.Get(TermsCode) then begin
            PaymentTerms.Init();
            PaymentTerms.Code := TermsCode;
            Evaluate(PaymentTerms."Due Date Calculation", Format(Days) + 'D');
            PaymentTerms.Description := Format(Days) + ' days';
            PaymentTerms.Insert(true);
            AddLine('OK  payment terms ' + TermsCode + ' created');
        end;
        exit(TermsCode);
    end;

    // Like CreateOrder, but with a fixed number (PO-1005 ...) when the series allows typed
    // numbers, and the order date of the fake BC.
    local procedure CreateOrderNo(Scenario: Text; VendorNo: Code[20]; WantedNo: Code[20]; OrderDate: Date; var PurchaseHeader: Record "Purchase Header"): Boolean
    var
        Existing: Record "Purchase Header";
    begin
        if FindOrder(Scenario, PurchaseHeader) then begin
            AddLine('--  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' already exists');
            exit(false);
        end;
        if not Vendor_Exists(VendorNo) then begin
            AddWarning('scenario ' + Scenario + ': vendor ' + VendorNo + ' missing, order not created');
            exit(false);
        end;
        Clear(PurchaseHeader);
        PurchaseHeader.Init();
        PurchaseHeader."Document Type" := PurchaseHeader."Document Type"::Order;
        PurchaseHeader."No." := '';
        if OrderSeriesAllowsManual() and not Existing.Get(Existing."Document Type"::Order, WantedNo) then
            PurchaseHeader."No." := WantedNo;
        PurchaseHeader.Insert(true);
        PurchaseHeader.Validate("Buy-from Vendor No.", VendorNo);
        PurchaseHeader.Validate("Vendor Order No.", OrderTagPrefixTxt + Scenario);
        if LocationExists() then
            PurchaseHeader.Validate("Location Code", LocationTxt);
        PurchaseHeader.Validate("Order Date", OrderDate);
        PurchaseHeader.Validate("Document Date", OrderDate);
        PurchaseHeader.Modify(true);
        AddLine('OK  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' for vendor ' + VendorNo);
        exit(true);
    end;

    local procedure Vendor_Exists(VendorNo: Code[20]): Boolean
    var
        Vendor: Record Vendor;
    begin
        exit(Vendor.Get(VendorNo));
    end;

    local procedure AddGLLine(PurchaseHeader: Record "Purchase Header"; LineNo: Integer; LineDescription: Text[100]; Qty: Decimal; UnitCost: Decimal)
    var
        PurchaseLine: Record "Purchase Line";
        RecRef: RecordRef;
        AccountNo: Code[20];
    begin
        AccountNo := FindFreightAccount();
        if AccountNo = '' then begin
            AddWarning('no G/L account for freight (name containing "freight"): freight line not added');
            exit;
        end;
        PurchaseLine.Init();
        PurchaseLine."Document Type" := PurchaseHeader."Document Type";
        PurchaseLine."Document No." := PurchaseHeader."No.";
        PurchaseLine."Line No." := LineNo;
        PurchaseLine.Validate(Type, PurchaseLine.Type::"G/L Account");
        PurchaseLine.Validate("No.", AccountNo);
        PurchaseLine.Validate(Description, LineDescription);
        // GST group and SAC BEFORE quantity and price: BC India works out the tax when those are
        // validated (1.3.1; set afterwards, the freight line got no GST).
        if HsnExists(GstGroupServicesTxt, '996511') then begin
            RecRef.GetTable(PurchaseLine);
            SetFieldByName(RecRef, 'GST Group Code', GstGroupServicesTxt, true);
            SetFieldByName(RecRef, 'HSN/SAC Code', '996511', true);
            RecRef.SetTable(PurchaseLine);
        end;
        PurchaseLine.Validate(Quantity, Qty);
        PurchaseLine.Validate("Direct Unit Cost", UnitCost);
        PurchaseLine.Insert(true);
        AddLine('OK  freight line on G/L account ' + AccountNo);
    end;

    // Posts a receipt on a given date. Committed first, so a failure is reported, not fatal.
    local procedure PostReceiptOn(Scenario: Text; ShipmentNo: Code[35]; QtyLine1: Decimal; QtyLine2: Decimal; PostingDate: Date)
    var
        PurchaseHeader: Record "Purchase Header";
        PurchRcptHeader: Record "Purch. Rcpt. Header";
    begin
        if not FindOrder(Scenario, PurchaseHeader) then begin
            AddWarning('scenario ' + Scenario + ': no order found, receipt ' + ShipmentNo + ' not posted');
            exit;
        end;
        if ReceiptPosted(PurchaseHeader."No.", ShipmentNo) then begin
            AddLine('--  scenario ' + Scenario + ': receipt ' + ShipmentNo + ' already posted');
            exit;
        end;
        SetQtyToReceive(PurchaseHeader, 10000, QtyLine1);
        SetQtyToReceive(PurchaseHeader, 20000, QtyLine2);
        PurchaseHeader.Get(PurchaseHeader."Document Type", PurchaseHeader."No.");
        PurchaseHeader.Validate("Posting Date", PostingDate);
        PurchaseHeader."Vendor Shipment No." := ShipmentNo;
        PurchaseHeader.Receive := true;
        PurchaseHeader.Invoice := false;
        PurchaseHeader.Modify(true);
        Commit();
        if not Codeunit.Run(Codeunit::"Purch.-Post", PurchaseHeader) then begin
            AddWarning(StrSubstNo('scenario %1: receipt %2 not posted: %3', Scenario, ShipmentNo, GetLastErrorText()));
            exit;
        end;
        PurchRcptHeader.Reset();
        PurchRcptHeader.SetRange("Order No.", PurchaseHeader."No.");
        PurchRcptHeader.FindLast();
        AddLine(StrSubstNo('OK  scenario %1: posted receipt %2 on %3 (delivery challan %4)', Scenario, PurchRcptHeader."No.", PostingDate, ShipmentNo));
    end;

    // Scenario G: the order is already fully invoiced in BC (an invoice for it is a duplicate).
    local procedure PostInvoiceG()
    var
        PurchaseHeader: Record "Purchase Header";
        PurchaseLine: Record "Purchase Line";
    begin
        if not FindOrder('G', PurchaseHeader) then
            exit;
        PurchaseLine.SetRange("Document Type", PurchaseHeader."Document Type");
        PurchaseLine.SetRange("Document No.", PurchaseHeader."No.");
        PurchaseLine.SetFilter("Qty. Rcd. Not Invoiced", '<>0');
        if PurchaseLine.IsEmpty() then begin
            AddLine('--  scenario G: already invoiced');
            exit;
        end;
        PurchaseHeader.Validate("Posting Date", 20261114D);
        PurchaseHeader."Vendor Invoice No." := 'SP-TEST-G-INV';
        PurchaseHeader.Receive := false;
        PurchaseHeader.Invoice := true;
        PurchaseHeader.Modify(true);
        Commit();
        if not Codeunit.Run(Codeunit::"Purch.-Post", PurchaseHeader) then begin
            AddWarning('scenario G: invoice not posted (check GST posting setup): ' + GetLastErrorText());
            exit;
        end;
        AddLine('OK  scenario G: order invoiced in BC (SP-TEST-G-INV)');
    end;

    local procedure HsnExists(GstGroup: Text; HsnCode: Text): Boolean
    var
        RecRef: RecordRef;
        FldRef: FieldRef;
        TableNo: Integer;
        Found: Boolean;
    begin
        TableNo := FindTableNo('HSN/SAC');
        if TableNo = 0 then
            exit(false);
        RecRef.Open(TableNo);
        if not FindFieldByName(RecRef, 'GST Group Code', FldRef) then
            exit(false);
        FldRef.SetRange(GstGroup);
        if not FindFieldByName(RecRef, 'Code', FldRef) then
            exit(false);
        FldRef.SetRange(HsnCode);
        Found := not RecRef.IsEmpty();
        RecRef.Close();
        exit(Found);
    end;

    local procedure FindFreightAccount(): Code[20]
    var
        GLAccount: Record "G/L Account";
    begin
        GLAccount.SetRange("Account Type", GLAccount."Account Type"::Posting);
        GLAccount.SetRange("Direct Posting", true);
        GLAccount.SetRange(Blocked, false);
        GLAccount.SetFilter(Name, '@*freight*');
        if GLAccount.FindFirst() then
            exit(GLAccount."No.");
        exit('');
    end;

    local procedure OrderSeriesAllowsManual(): Boolean
    var
        PurchasesPayablesSetup: Record "Purchases & Payables Setup";
        NoSeries: Record "No. Series";
    begin
        PurchasesPayablesSetup.Get();
        if not NoSeries.Get(PurchasesPayablesSetup."Order Nos.") then
            exit(false);
        exit(NoSeries."Manual Nos.");
    end;

    local procedure CheckOptional(What: Text; Found: Boolean)
    begin
        if Found then
            AddLine('OK  ' + What)
        else
            AddLine('--  optional, not found: ' + What);
    end;

    // ---------------------------------------------------------------- checks

    local procedure EnsureNotProduction()
    var
        EnvironmentInformation: Codeunit "Environment Information";
    begin
        if EnvironmentInformation.IsProduction() then
            Error('Smart Payables test data may only be created in a sandbox environment.');
    end;

    local procedure FindTemplates(): Boolean
    begin
        TemplateVendor.Reset();
        TemplateVendor.SetFilter("No.", '<>SP-*');
        TemplateVendor.SetFilter("Gen. Bus. Posting Group", '<>%1', '');
        TemplateVendor.SetFilter("Vendor Posting Group", '<>%1', '');
        if not TemplateVendor.FindFirst() then begin
            AddWarning('no existing vendor with posting groups to copy from (use a copy of the demo company)');
            exit(false);
        end;
        TemplateItem.Reset();
        TemplateItem.SetFilter("No.", '<>SP-*');
        TemplateItem.SetRange(Type, TemplateItem.Type::Inventory);
        TemplateItem.SetFilter("Gen. Prod. Posting Group", '<>%1', '');
        TemplateItem.SetFilter("Inventory Posting Group", '<>%1', '');
        if not TemplateItem.FindFirst() then begin
            AddWarning('no existing inventory item with posting groups to copy from (use a copy of the demo company)');
            exit(false);
        end;
        exit(true);
    end;

    local procedure CheckUnitOfMeasure(UnitOfMeasureCode: Code[10])
    var
        UnitOfMeasure: Record "Unit of Measure";
    begin
        if UnitOfMeasure.Get(UnitOfMeasureCode) then
            AddLine('OK  unit of measure ' + UnitOfMeasureCode)
        else
            AddWarning('unit of measure ' + UnitOfMeasureCode + ' is missing');
    end;

    local procedure CheckCompanyGstin()
    var
        CompanyInformation: Record "Company Information";
        RecRef: RecordRef;
        FldRef: FieldRef;
    begin
        CompanyInformation.Get();
        RecRef.GetTable(CompanyInformation);
        if not FindFieldByName(RecRef, 'GST Registration No.', FldRef) then begin
            AddWarning('Company Information has no "GST Registration No." field: is this the India localization?');
            exit;
        end;
        if Format(FldRef.Value()) = '' then
            AddWarning('Company Information: GST Registration No. is empty')
        else
            AddLine('OK  company GSTIN ' + Format(FldRef.Value()));
    end;

    local procedure CheckManualNumbers()
    var
        PurchasesPayablesSetup: Record "Purchases & Payables Setup";
        InventorySetup: Record "Inventory Setup";
    begin
        PurchasesPayablesSetup.Get();
        CheckSeriesAllowsManual('Vendor Nos.', PurchasesPayablesSetup."Vendor Nos.");
        InventorySetup.Get();
        CheckSeriesAllowsManual('Item Nos.', InventorySetup."Item Nos.");
    end;

    local procedure CheckSeriesAllowsManual(SetupName: Text; SeriesCode: Code[20])
    var
        NoSeries: Record "No. Series";
    begin
        if SeriesCode = '' then begin
            AddWarning(SetupName + ' has no number series');
            exit;
        end;
        if not NoSeries.Get(SeriesCode) then begin
            AddWarning(SetupName + ' series ' + SeriesCode + ' not found');
            exit;
        end;
        if NoSeries."Manual Nos." then
            AddLine('OK  ' + SetupName + ' series ' + SeriesCode + ' allows manual numbers')
        else
            AddWarning(SetupName + ' series ' + SeriesCode + ': turn on "Manual Nos." (test codes start with SP-)');
    end;

    // Looks up a table by name, then a record by up to two field values.
    local procedure CheckRecordByName(TableName: Text; Field1: Text; Value1: Text; Field2: Text; Value2: Text)
    var
        RecRef: RecordRef;
        TableNo: Integer;
        Description: Text;
    begin
        Description := TableName + ' ' + Value1;
        if Field2 <> '' then
            Description += ' / ' + Value2;
        TableNo := FindTableNo(TableName);
        if TableNo = 0 then begin
            AddWarning('table "' + TableName + '" not found: is this the India localization?');
            exit;
        end;
        RecRef.Open(TableNo);
        if not SetFilterByName(RecRef, Field1, Value1) then
            exit;
        if Field2 <> '' then
            if not SetFilterByName(RecRef, Field2, Value2) then
                exit;
        if RecRef.IsEmpty() then
            AddWarning(Description + ' is missing')
        else
            AddLine('OK  ' + Description);
        RecRef.Close();
    end;

    // ---------------------------------------------------------------- field-by-name helpers

    local procedure FindTableNo(TableName: Text): Integer
    var
        AllObjWithCaption: Record AllObjWithCaption;
    begin
        AllObjWithCaption.SetRange("Object Type", AllObjWithCaption."Object Type"::Table);
        AllObjWithCaption.SetRange("Object Name", TableName);
        if AllObjWithCaption.FindFirst() then
            exit(AllObjWithCaption."Object ID");
        exit(0);
    end;

    local procedure FindFieldByName(var RecRef: RecordRef; FieldName: Text; var FldRef: FieldRef): Boolean
    var
        i: Integer;
    begin
        for i := 1 to RecRef.FieldCount() do begin
            FldRef := RecRef.FieldIndex(i);
            if FldRef.Name() = FieldName then
                exit(true);
        end;
        exit(false);
    end;

    local procedure SetFilterByName(var RecRef: RecordRef; FieldName: Text; Value: Text): Boolean
    var
        FldRef: FieldRef;
    begin
        if not FindFieldByName(RecRef, FieldName, FldRef) then begin
            AddWarning('field "' + FieldName + '" not found on table ' + RecRef.Name());
            exit(false);
        end;
        FldRef.SetRange(Value);
        exit(true);
    end;

    // Sets and validates a field by name. Quiet = true: a missing field is skipped without a warning.
    local procedure SetFieldByName(var RecRef: RecordRef; FieldName: Text; Value: Text; Quiet: Boolean): Boolean
    var
        FldRef: FieldRef;
    begin
        if not FindFieldByName(RecRef, FieldName, FldRef) then begin
            if not Quiet then
                AddWarning('field "' + FieldName + '" not found on ' + RecRef.Name() + ': value ' + Value + ' not set');
            exit(false);
        end;
        if not Evaluate(FldRef, Value) then begin
            AddWarning('field "' + FieldName + '" on ' + RecRef.Name() + ' does not accept "' + Value + '"');
            exit(false);
        end;
        FldRef.Validate(FldRef.Value());
        exit(true);
    end;

    // ---------------------------------------------------------------- 1.3 location and redo helpers

    local procedure LocationExists(): Boolean
    var
        Location: Record Location;
    begin
        exit(Location.Get(LocationTxt));
    end;

    // A receipt counts as posted unless it was undone (its quantities add up to 0).
    local procedure ReceiptPosted(OrderNo: Code[20]; ShipmentNo: Code[35]): Boolean
    var
        PurchRcptHeader: Record "Purch. Rcpt. Header";
        PurchRcptLine: Record "Purch. Rcpt. Line";
        Total: Decimal;
    begin
        PurchRcptHeader.SetRange("Order No.", OrderNo);
        PurchRcptHeader.SetRange("Vendor Shipment No.", ShipmentNo);
        if PurchRcptHeader.FindSet() then
            repeat
                Total := 0;
                PurchRcptLine.SetRange("Document No.", PurchRcptHeader."No.");
                if PurchRcptLine.FindSet() then
                    repeat
                        Total += PurchRcptLine.Quantity;
                    until PurchRcptLine.Next() = 0;
                if Total <> 0 then
                    exit(true);
            until PurchRcptHeader.Next() = 0;
        exit(false);
    end;

    local procedure GInvoiced(): Boolean
    var
        PurchInvHeader: Record "Purch. Inv. Header";
    begin
        PurchInvHeader.SetRange("Buy-from Vendor No.", 'SP-V002');
        PurchInvHeader.SetRange("Vendor Invoice No.", InvoiceGTxt);
        exit(not PurchInvHeader.IsEmpty());
    end;

    // Location PUNE: the company's plant in Maharashtra with the company GSTIN. BC India takes the
    // "Location State Code" for the GST rate from the order's location: without one, GST is 0.
    local procedure EnsureLocation()
    var
        Location: Record Location;
        RecRef: RecordRef;
    begin
        if Location.Get(LocationTxt) then
            AddLine('--  location ' + LocationTxt + ' already exists')
        else begin
            if not GstRegistrationExists(CompanyGstinTxt) then begin
                AddWarning('GST Registration No. ' + CompanyGstinTxt + ' (state ' + StateMaharashtraTxt + ') is missing on page "GST Registration Nos.": add it, then run "Prepare setup" again');
                exit;
            end;
            Location.Init();
            Location.Code := LocationTxt;
            Location.Name := 'Pune plant';
            Location.Address := 'Plot 14, MIDC Bhosari';
            Location.City := 'Pune';
            Location.Insert(true);
            RecRef.GetTable(Location);
            SetFieldByName(RecRef, 'State Code', StateMaharashtraTxt, false);
            SetFieldByName(RecRef, 'GST Registration No.', CompanyGstinTxt, false);
            RecRef.Modify(true);
            AddLine('OK  location ' + LocationTxt + ' "Pune plant" created (state ' + StateMaharashtraTxt + ', GSTIN ' + CompanyGstinTxt + ')');
        end;
        CopyInventoryPostingSetup();
    end;

    local procedure GstRegistrationExists(Gstin: Text): Boolean
    var
        RecRef: RecordRef;
        FldRef: FieldRef;
        TableNo: Integer;
        Found: Boolean;
    begin
        TableNo := FindTableNo('GST Registration Nos.');
        if TableNo = 0 then
            exit(false);
        RecRef.Open(TableNo);
        if not FindFieldByName(RecRef, 'Code', FldRef) then
            exit(false);
        FldRef.SetRange(Gstin);
        Found := not RecRef.IsEmpty();
        RecRef.Close();
        exit(Found);
    end;

    // Receipts on PUNE need an inventory posting setup per posting group: copied from the
    // blank-location lines.
    local procedure CopyInventoryPostingSetup()
    var
        FromSetup: Record "Inventory Posting Setup";
        ToSetup: Record "Inventory Posting Setup";
        Copied: Integer;
    begin
        FromSetup.SetRange("Location Code", '');
        if FromSetup.FindSet() then
            repeat
                if not ToSetup.Get(LocationTxt, FromSetup."Invt. Posting Group Code") then begin
                    ToSetup := FromSetup;
                    ToSetup."Location Code" := LocationTxt;
                    ToSetup.Insert(true);
                    Copied += 1;
                end;
            until FromSetup.Next() = 0;
        if Copied > 0 then
            AddLine(StrSubstNo('OK  inventory posting setup for %1: %2 line(s) copied', LocationTxt, Copied))
        else
            AddLine('--  inventory posting setup for ' + LocationTxt + ' already there');
    end;

    local procedure CheckLocation()
    var
        Location: Record Location;
        RecRef: RecordRef;
        FldRef: FieldRef;
    begin
        if not Location.Get(LocationTxt) then begin
            AddWarning('location ' + LocationTxt + ' is missing: run "Prepare setup" (without it BC calculates no GST)');
            exit;
        end;
        RecRef.GetTable(Location);
        if FindFieldByName(RecRef, 'State Code', FldRef) then
            if Format(FldRef.Value()) <> StateMaharashtraTxt then begin
                AddWarning('location ' + LocationTxt + ': State Code should be ' + StateMaharashtraTxt);
                exit;
            end;
        if FindFieldByName(RecRef, 'GST Registration No.', FldRef) then
            if Format(FldRef.Value()) = '' then begin
                AddWarning('location ' + LocationTxt + ': GST Registration No. is empty');
                exit;
            end;
        AddLine('OK  location ' + LocationTxt + ' with state and GST registration');
    end;

    // ---------------------------------------------------------------- 1.2 setup helpers

    local procedure EnsureUnitOfMeasure(UnitOfMeasureCode: Code[10]; UomDescription: Text[50])
    var
        UnitOfMeasure: Record "Unit of Measure";
    begin
        if UnitOfMeasure.Get(UnitOfMeasureCode) then begin
            AddLine('--  unit of measure ' + UnitOfMeasureCode + ' already exists');
            exit;
        end;
        UnitOfMeasure.Init();
        UnitOfMeasure.Code := UnitOfMeasureCode;
        UnitOfMeasure.Description := UomDescription;
        UnitOfMeasure.Insert(true);
        AddLine('OK  unit of measure ' + UnitOfMeasureCode + ' created');
    end;

    local procedure EnsureManualNumbers()
    var
        PurchasesPayablesSetup: Record "Purchases & Payables Setup";
        InventorySetup: Record "Inventory Setup";
    begin
        PurchasesPayablesSetup.Get();
        InventorySetup.Get();
        AllowManualNos('Vendor Nos.', PurchasesPayablesSetup."Vendor Nos.");
        AllowManualNos('Item Nos.', InventorySetup."Item Nos.");
        AllowManualNos('Order Nos. (purchase orders)', PurchasesPayablesSetup."Order Nos.");
    end;

    local procedure AllowManualNos(SetupName: Text; SeriesCode: Code[20])
    var
        NoSeries: Record "No. Series";
    begin
        if (SeriesCode = '') or not NoSeries.Get(SeriesCode) then begin
            AddWarning(SetupName + ': no number series set up');
            exit;
        end;
        if NoSeries."Manual Nos." then begin
            AddLine('--  ' + SetupName + ' series ' + SeriesCode + ' already allows typed numbers');
            exit;
        end;
        NoSeries.Validate("Manual Nos.", true);
        NoSeries.Modify(true);
        AddLine('OK  ' + SetupName + ' series ' + SeriesCode + ': "Manual Nos." turned on');
    end;

    local procedure EnsureGstGroup(GroupCode: Text; GroupType: Text; GroupDescription: Text)
    var
        RecRef: RecordRef;
        TableNo: Integer;
    begin
        TableNo := FindTableNo('GST Group');
        if TableNo = 0 then begin
            AddWarning('table "GST Group" not found: is this the India localization?');
            exit;
        end;
        RecRef.Open(TableNo);
        if not SetFilterByName(RecRef, 'Code', GroupCode) then
            exit;
        if not RecRef.IsEmpty() then begin
            AddLine('--  GST group ' + GroupCode + ' already exists');
            RecRef.Close();
            exit;
        end;
        RecRef.Reset();
        RecRef.Init();
        if not SetKeyByName(RecRef, 'Code', GroupCode) then
            exit;
        SetFieldByName(RecRef, 'GST Group Type', GroupType, false);
        SetFieldByName(RecRef, 'Description', GroupDescription, true);
        if RecRef.Insert(true) then
            AddLine('OK  GST group ' + GroupCode + ' (' + GroupType + ') created')
        else
            AddWarning('GST group ' + GroupCode + ' could not be created (already exists?)');
        RecRef.Close();
    end;

    local procedure EnsureHsn(GroupCode: Text; HsnCode: Text; HsnType: Text; HsnDescription: Text)
    var
        RecRef: RecordRef;
        TableNo: Integer;
    begin
        if HsnExists(GroupCode, HsnCode) then begin
            AddLine('--  HSN/SAC ' + HsnCode + ' in group ' + GroupCode + ' already exists');
            exit;
        end;
        TableNo := FindTableNo('HSN/SAC');
        if TableNo = 0 then begin
            AddWarning('table "HSN/SAC" not found: is this the India localization?');
            exit;
        end;
        RecRef.Open(TableNo);
        RecRef.Init();
        if not SetKeyByName(RecRef, 'GST Group Code', GroupCode) then
            exit;
        if not SetKeyByName(RecRef, 'Code', HsnCode) then
            exit;
        SetFieldByName(RecRef, 'Type', HsnType, true);
        SetFieldByName(RecRef, 'Description', HsnDescription, true);
        if RecRef.Insert(true) then
            AddLine('OK  HSN/SAC ' + HsnCode + ' (' + HsnType + ') in group ' + GroupCode + ' created')
        else
            AddWarning('HSN/SAC ' + HsnCode + ' could not be created (already exists?)');
        RecRef.Close();
    end;

    // Creates G/L account SP-FREIGHT ("Freight Inward"), copying the posting setup of an existing
    // direct-posting purchase account. Skipped if any account with "freight" in its name exists.
    local procedure EnsureFreightAccount()
    var
        Template: Record "G/L Account";
        GLAccount: Record "G/L Account";
    begin
        if FindFreightAccount() <> '' then begin
            AddLine('--  freight G/L account ' + FindFreightAccount() + ' already exists');
            SetFreightGst(FindFreightAccount());
            exit;
        end;
        Template.SetRange("Account Type", Template."Account Type"::Posting);
        Template.SetRange("Income/Balance", Template."Income/Balance"::"Income Statement");
        Template.SetRange("Direct Posting", true);
        Template.SetRange(Blocked, false);
        Template.SetRange("Gen. Posting Type", Template."Gen. Posting Type"::Purchase);
        Template.SetFilter("Gen. Prod. Posting Group", '<>%1', '');
        if not Template.FindFirst() then begin
            AddWarning('no direct-posting purchase G/L account to copy from: create a freight account by hand');
            exit;
        end;
        GLAccount.Init();
        GLAccount.TransferFields(Template, false);
        GLAccount."No." := FreightAccountTxt;
        GLAccount.Name := 'Freight Inward';
        GLAccount."Search Name" := 'FREIGHT INWARD';
        GLAccount.Totaling := '';
        GLAccount.Insert(true);
        AddLine('OK  G/L account ' + FreightAccountTxt + ' "Freight Inward" created (posting setup copied from ' + Template."No." + ')');
        SetFreightGst(FreightAccountTxt);
    end;

    // 1.3.2: GST group and SAC on the G/L account card itself, as BC India expects: an order line
    // copies them when the account is chosen (like an item), so BC calculates the freight GST.
    local procedure SetFreightGst(AccountNo: Code[20])
    var
        GLAccount: Record "G/L Account";
        RecRef: RecordRef;
        FldRef: FieldRef;
    begin
        if not HsnExists(GstGroupServicesTxt, '996511') then begin
            AddLine('--  HSN/SAC 996511 missing: freight account ' + AccountNo + ' left without GST');
            exit;
        end;
        GLAccount.Get(AccountNo);
        RecRef.GetTable(GLAccount);
        if FindFieldByName(RecRef, 'HSN/SAC Code', FldRef) then
            if (Format(FldRef.Value()) = '996511') then begin
                AddLine('--  freight account ' + AccountNo + ' already has GST group ' + GstGroupServicesTxt + ' / SAC 996511');
                exit;
            end;
        if not SetFieldByName(RecRef, 'GST Group Code', GstGroupServicesTxt, false) then
            exit;
        SetFieldByName(RecRef, 'HSN/SAC Code', '996511', false);
        RecRef.Modify(true);
        AddLine('OK  freight account ' + AccountNo + ': GST group ' + GstGroupServicesTxt + ', SAC 996511');
    end;

    // Sets a key field before Insert (no validation: the record doesn't exist yet).
    local procedure SetKeyByName(var RecRef: RecordRef; FieldName: Text; Value: Text): Boolean
    var
        FldRef: FieldRef;
    begin
        if not FindFieldByName(RecRef, FieldName, FldRef) then begin
            AddWarning('field "' + FieldName + '" not found on table ' + RecRef.Name());
            exit(false);
        end;
        if not Evaluate(FldRef, Value) then begin
            AddWarning('field "' + FieldName + '" on ' + RecRef.Name() + ' does not accept "' + Value + '"');
            exit(false);
        end;
        exit(true);
    end;

    // ---------------------------------------------------------------- log

    local procedure StartLog()
    begin
        Clear(Log);
        Warnings := 0;
    end;

    local procedure AddLine(LineText: Text)
    begin
        Log.AppendLine(LineText);
    end;

    local procedure AddWarning(LineText: Text)
    begin
        Warnings += 1;
        Log.AppendLine('!!  ' + LineText);
    end;
}
