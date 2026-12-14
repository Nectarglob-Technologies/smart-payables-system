codeunit 50100 "SP Test Data Mgt."
{
    // Creates the Smart Payables test scenarios in the CURRENT company.
    // Run it from page "Smart Payables Test Data". Sandbox only: it refuses to run in production.
    //
    // The India GST fields (GST Registration No., State Code, HSN/SAC Code, ...) belong to the
    // India localization apps. To avoid a compile-time dependency on those apps, they are set by
    // field NAME at runtime. A name that doesn't exist in your version is reported, not fatal.
    //
    // Version 2: adds "Prepare company" (location SP-PUNE with its GST registration and inventory
    // posting setup, GST Setup tax type), puts every test order on location SP-PUNE so BC India
    // calculates GST, and fixes the vendor field order (GSTIN before GST Vendor Type).

    var
        Log: TextBuilder;
        Warnings: Integer;
        TemplateVendor: Record Vendor;
        TemplateItem: Record Item;
        // ---- Codes from docs/bc_gst_setup_checklist.md: edit here if your sandbox uses others ----
        StateGujaratTxt: Label 'GJ', Locked = true;
        StateMaharashtraTxt: Label 'MH', Locked = true;
        StateKarnatakaTxt: Label 'KA', Locked = true;
        GstGroupGoodsTxt: Label 'SP-G18', Locked = true;
        GstGroupServicesTxt: Label 'SP-S18', Locked = true;
        OrderTagPrefixTxt: Label 'SP-TEST-', Locked = true;
        LocationPuneTxt: Label 'SP-PUNE', Locked = true;
        CompanyGstinMhTxt: Label '27AABCS1234K1ZG', Locked = true;
        GstTaxTypeTxt: Label 'GST', Locked = true;

    // ---------------------------------------------------------------- public

    procedure PrepareCompany(): Text
    begin
        StartLog();
        EnsureNotProduction();
        AddLine('Preparing company ' + CompanyName() + ':');
        DoPrepareCompany();
        AddLine('');
        if Warnings = 0 then
            AddLine('Company prepared, no warnings.')
        else
            AddLine(StrSubstNo('Done with %1 warning(s): send this text to the Smart Payables team.', Warnings));
        exit(Log.ToText());
    end;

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
        CheckRecordByName('GST Registration Nos.', 'Code', CompanyGstinMhTxt, '', '');

        CheckCompanyGstin();
        CheckManualNumbers();
        CheckLocationAndGstSetup();

        if FindTemplates() then
            AddLine(StrSubstNo('OK  posting groups will be copied from vendor %1 and item %2', TemplateVendor."No.", TemplateItem."No."));

        AddLine('');
        if Warnings = 0 then
            AddLine('All prerequisites found. You can run "Create test data".')
        else
            AddLine(StrSubstNo('%1 problem(s) found. Fix them (see docs/bc_gst_setup_checklist.md), then check again.', Warnings));
        exit(Log.ToText());
    end;

    procedure CreateTestData(): Text
    var
        PurchaseHeader: Record "Purchase Header";
    begin
        StartLog();
        EnsureNotProduction();
        if not FindTemplates() then
            Error('No existing vendor or item to copy posting groups from. Run "Check prerequisites" first.');
        AddLine('Creating Smart Payables test data in company ' + CompanyName() + ':');

        // Location, posting setup and GST Setup first: the orders below need them.
        DoPrepareCompany();

        // Vendors (fictional; GSTINs have valid check digits but must never be sent to a live GST lookup)
        CreateVendor('SP-V001', 'Apex Steel Supplies', 'Ahmedabad', StateGujaratTxt, 'AAACA5678M', '24AAACA5678M1ZD');
        CreateVendor('SP-V002', 'Pune Fasteners Pvt Ltd', 'Pune', StateMaharashtraTxt, 'AADCP4321Q', '27AADCP4321Q1Z3');
        CreateVendor('SP-V003', 'Bright IT Services Pvt Ltd', 'Bengaluru', StateKarnatakaTxt, 'AAFCB8765R', '29AAFCB8765R1ZL');

        // Verified bank accounts (fictional numbers; "SPTB" = Smart Payables Test Bank)
        CreateBankAccount('SP-V001', 'MAIN', 'Apex Steel - Test Bank', '50100012349087', 'SPTB0000101');
        CreateBankAccount('SP-V002', 'MAIN', 'Pune Fasteners - Test Bank', '000405012345', 'SPTB0000202');
        CreateBankAccount('SP-V003', 'MAIN', 'Bright IT - Test Bank', '30123456789', 'SPTB0000303');

        // Items
        CreateItem('SP-ROD12', 'MS steel rod 12mm', 'KG', false, GstGroupGoodsTxt, '7214');
        CreateItem('SP-PLATE5', 'Steel plate 5mm', 'PCS', false, GstGroupGoodsTxt, '7208');
        CreateItem('SP-BOLT10', 'Hex bolt M10', 'PCS', false, GstGroupGoodsTxt, '7318');
        CreateItem('SP-ITSUP', 'IT support services', 'HOUR', true, GstGroupServicesTxt, '998313');

        // Scenario A: the worked example. Rod arrives in two deliveries, 10 plates never arrive.
        if CreateOrder('A', 'SP-V001', PurchaseHeader) then begin
            AddOrderLine(PurchaseHeader, 10000, 'SP-ROD12', 1000, 60);
            AddOrderLine(PurchaseHeader, 20000, 'SP-PLATE5', 50, 1200);
        end;
        PostReceipt('A', 'DC-501', 600, 40);
        PostReceipt('A', 'DC-502', 400, 0);

        // Scenarios B + C: two POs for the same item, both fully received (one invoice will cover both).
        if CreateOrder('B', 'SP-V002', PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-BOLT10', 500, 12);
        PostReceipt('B', 'DC-611', 500, 0);
        if CreateOrder('C', 'SP-V002', PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-BOLT10', 300, 12);
        PostReceipt('C', 'DC-612', 300, 0);

        // Scenario D: a service PO with no receipt (two-way matching).
        if CreateOrder('D', 'SP-V003', PurchaseHeader) then
            AddOrderLine(PurchaseHeader, 10000, 'SP-ITSUP', 40, 1500);

        AddLine('');
        ListOrders();
        AddLine('');
        AddLine('Check GST: open order SP-TEST-B, Statistics. Expected GST Amount 1,080.00 (CGST 540 + SGST 540).');
        if Warnings = 0 then
            AddLine('Done, no warnings.')
        else
            AddLine(StrSubstNo('Done with %1 warning(s): send this text to the Smart Payables team.', Warnings));
        exit(Log.ToText());
    end;

    // ---------------------------------------------------------------- company preparation

    local procedure DoPrepareCompany()
    begin
        EnsureLocation();
        EnsureInventoryPostingSetup();
        EnsureGstSetupTaxType();
    end;

    local procedure EnsureLocation()
    var
        Location: Record Location;
        RecRef: RecordRef;
    begin
        if not Location.Get(LocationPuneTxt) then begin
            Location.Init();
            Location.Code := LocationPuneTxt;
            Location.Name := 'Pune warehouse (Smart Payables test)';
            Location.Insert(true);
            AddLine('OK  location ' + LocationPuneTxt + ' created');
        end else
            AddLine('--  location ' + LocationPuneTxt + ' already exists');

        // Buyer GST details: state first, then the GSTIN (BC checks the GSTIN against the state).
        Location.Get(LocationPuneTxt);
        RecRef.GetTable(Location);
        if FieldValueByName(RecRef, 'State Code') <> StateMaharashtraTxt then
            SetFieldByName(RecRef, 'State Code', StateMaharashtraTxt, false);
        if FieldValueByName(RecRef, 'GST Registration No.') <> CompanyGstinMhTxt then
            SetFieldByName(RecRef, 'GST Registration No.', CompanyGstinMhTxt, false);
        RecRef.Modify(true);
        AddLine('OK  location ' + LocationPuneTxt + ': state ' + FieldValueByName(RecRef, 'State Code') +
            ', GSTIN ' + FieldValueByName(RecRef, 'GST Registration No.'));
    end;

    // Copies every inventory posting setup row of the blank location to SP-PUNE (same accounts).
    local procedure EnsureInventoryPostingSetup()
    var
        BlankSetup: Record "Inventory Posting Setup";
        NewSetup: Record "Inventory Posting Setup";
        Created: Integer;
    begin
        BlankSetup.SetRange("Location Code", '');
        if not BlankSetup.FindSet() then begin
            AddWarning('Inventory Posting Setup has no rows without a location to copy from');
            exit;
        end;
        repeat
            if not NewSetup.Get(LocationPuneTxt, BlankSetup."Invt. Posting Group Code") then begin
                NewSetup.Init();
                NewSetup.TransferFields(BlankSetup);
                NewSetup."Location Code" := LocationPuneTxt;
                NewSetup.Insert(true);
                Created += 1;
            end;
        until BlankSetup.Next() = 0;
        AddLine(StrSubstNo('OK  inventory posting setup for %1: %2 row(s) added, copied from the rows without a location', LocationPuneTxt, Created));
    end;

    local procedure EnsureGstSetupTaxType()
    var
        RecRef: RecordRef;
        TableNo: Integer;
    begin
        TableNo := FindTableNo('GST Setup');
        if TableNo = 0 then begin
            AddWarning('table "GST Setup" not found: is this the India localization?');
            exit;
        end;
        RecRef.Open(TableNo);
        if not RecRef.FindFirst() then begin
            RecRef.Init();
            RecRef.Insert(true);
        end;
        if FieldValueByName(RecRef, 'GST Tax Type') = '' then begin
            if SetFieldByName(RecRef, 'GST Tax Type', GstTaxTypeTxt, false) then begin
                RecRef.Modify(true);
                AddLine('OK  GST Setup: GST Tax Type set to ' + GstTaxTypeTxt);
            end;
        end else
            AddLine('OK  GST Setup: GST Tax Type is ' + FieldValueByName(RecRef, 'GST Tax Type'));
        RecRef.Close();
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

        // India fields, in the order BC validates them: state and PAN, then the GSTIN, then the vendor type.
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
        SetFieldByName(RecRef, 'GST Group Code', GstGroup, false);
        SetFieldByName(RecRef, 'HSN/SAC Code', HsnSac, false);
        SetFieldByName(RecRef, 'GST Credit', 'Availment', false);
        RecRef.Modify(true);
        AddLine('OK  item ' + No + ' ' + ItemDescription + ' (HSN/SAC ' + HsnSac + ')');
    end;

    local procedure CreateOrder(Scenario: Text; VendorNo: Code[20]; var PurchaseHeader: Record "Purchase Header"): Boolean
    begin
        if FindOrder(Scenario, PurchaseHeader) then begin
            AddLine('--  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' already exists');
            exit(false);
        end;
        Clear(PurchaseHeader);
        PurchaseHeader.Init();
        PurchaseHeader."Document Type" := PurchaseHeader."Document Type"::Order;
        PurchaseHeader."No." := '';
        PurchaseHeader.Insert(true);
        PurchaseHeader.Validate("Buy-from Vendor No.", VendorNo);
        // The location gives BC India the buyer's state and GSTIN, which it needs to calculate GST.
        PurchaseHeader.Validate("Location Code", LocationPuneTxt);
        PurchaseHeader.Validate("Vendor Order No.", OrderTagPrefixTxt + Scenario);
        PurchaseHeader.Modify(true);
        AddLine('OK  scenario ' + Scenario + ': order ' + PurchaseHeader."No." + ' for vendor ' + VendorNo + ' at location ' + LocationPuneTxt);
        exit(true);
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
        PurchaseLine.Validate("Location Code", PurchaseHeader."Location Code");
        PurchaseLine.Validate(Quantity, Qty);
        PurchaseLine.Validate("Direct Unit Cost", UnitCost);
        PurchaseLine.Insert(true);
    end;

    local procedure PostReceipt(Scenario: Text; ShipmentNo: Code[35]; QtyLine1: Decimal; QtyLine2: Decimal)
    var
        PurchaseHeader: Record "Purchase Header";
        PurchRcptHeader: Record "Purch. Rcpt. Header";
    begin
        if not FindOrder(Scenario, PurchaseHeader) then begin
            AddWarning('scenario ' + Scenario + ': no order found, receipt ' + ShipmentNo + ' not posted');
            exit;
        end;
        PurchRcptHeader.SetRange("Order No.", PurchaseHeader."No.");
        PurchRcptHeader.SetRange("Vendor Shipment No.", ShipmentNo);
        if not PurchRcptHeader.IsEmpty() then begin
            AddLine('--  scenario ' + Scenario + ': receipt ' + ShipmentNo + ' already posted');
            exit;
        end;

        SetQtyToReceive(PurchaseHeader, 10000, QtyLine1);
        SetQtyToReceive(PurchaseHeader, 20000, QtyLine2);

        PurchaseHeader.Get(PurchaseHeader."Document Type", PurchaseHeader."No.");
        PurchaseHeader."Vendor Shipment No." := ShipmentNo;
        PurchaseHeader.Receive := true;
        PurchaseHeader.Invoice := false;
        PurchaseHeader.Modify(true);
        Codeunit.Run(Codeunit::"Purch.-Post", PurchaseHeader);

        PurchRcptHeader.FindLast();
        AddLine(StrSubstNo('OK  scenario %1: posted receipt %2 (delivery challan %3)', Scenario, PurchRcptHeader."No.", ShipmentNo));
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
                AddLine('    ' + PurchaseHeader."No." + ' = ' + PurchaseHeader."Vendor Order No." + ' (location ' + PurchaseHeader."Location Code" + ')');
            until PurchaseHeader.Next() = 0;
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

    // Location and GST Setup are created by "Prepare company" (and by "Create test data"),
    // so a missing one is reported as information, not as a problem.
    local procedure CheckLocationAndGstSetup()
    var
        Location: Record Location;
        RecRef: RecordRef;
        TableNo: Integer;
    begin
        if Location.Get(LocationPuneTxt) then begin
            RecRef.GetTable(Location);
            AddLine('OK  location ' + LocationPuneTxt + ' (state ' + FieldValueByName(RecRef, 'State Code') +
                ', GSTIN ' + FieldValueByName(RecRef, 'GST Registration No.') + ')');
        end else
            AddLine('--  location ' + LocationPuneTxt + ' not found: "Create test data" will create it');

        TableNo := FindTableNo('GST Setup');
        if TableNo = 0 then begin
            AddWarning('table "GST Setup" not found: is this the India localization?');
            exit;
        end;
        Clear(RecRef);
        RecRef.Open(TableNo);
        if RecRef.FindFirst() and (FieldValueByName(RecRef, 'GST Tax Type') <> '') then
            AddLine('OK  GST Setup: GST Tax Type is ' + FieldValueByName(RecRef, 'GST Tax Type'))
        else
            AddLine('--  GST Setup: GST Tax Type is empty: "Create test data" will set it to ' + GstTaxTypeTxt);
        RecRef.Close();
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

    // Returns a field's value as text, or '' if the field doesn't exist.
    local procedure FieldValueByName(var RecRef: RecordRef; FieldName: Text): Text
    var
        FldRef: FieldRef;
    begin
        if not FindFieldByName(RecRef, FieldName, FldRef) then
            exit('');
        exit(Format(FldRef.Value()));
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
