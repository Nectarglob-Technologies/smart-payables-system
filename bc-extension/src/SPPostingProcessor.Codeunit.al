codeunit 50122 "SP Posting Processor"
{
    // 1.4 (B6a): does one posting request (1.5, B6b: also credit memos, currency, TDS section,
    // Bill of Entry). Run with Codeunit.Run: on any error everything it
    // did is rolled back (no half-made invoice in BC) and the error text is kept on the request.
    //
    // Purchase invoice payload (JSON, made by the Smart Payables backend):
    // {"vendorNo", "vendorInvoiceNo", "documentDate", "postingDate", "dueDate", "locationCode",
    //  "currencyCode" ('' = local), "onHold": true/false, "post": true/false,
    //  "billOfEntry": {"no", "date", "value"} (imports only),
    //  "appliesToDocNo" (credit memos: the posted invoice it reduces),
    //  "lines": [
    //    {"kind": "receipt", "receiptNo", "receiptLineNo", "quantity", "directUnitCost",
    //     "locationCode", "dimension1", "dimension2"},          <- from BC's "Get Receipt Lines"
    //    {"kind": "item", "no", "description", "quantity", "directUnitCost", ...},
    //    {"kind": "gl", "no", "description", "quantity", "directUnitCost", "gstGroupCode",
    //     "hsnSacCode", ...},
    //    {"kind": "charge", "no" (item charge), "description", "directUnitCost",
    //     "assignments": [{"receiptNo", "receiptLineNo", "share"}]}  <- share of 1
    //  ]}
    // Every line can also carry "tdsSection", and for imports "gstAssessableValue" and
    // "customDutyAmount". A credit memo has the same shape (vendorInvoiceNo = our debit note no.).
    // GST is calculated by BC's India tax engine from the GST group and HSN/SAC.
    TableNo = "SP Posting Request";

    trigger OnRun()
    begin
        case Rec."Request Type" of
            Rec."Request Type"::PurchaseInvoice:
                CreateDocument(Rec, false);
            Rec."Request Type"::CreditMemo:
                CreateDocument(Rec, true);
            Rec."Request Type"::PaymentHold:
                SetPaymentHold(Rec);
        end;
    end;

    local procedure CreateDocument(var Request: Record "SP Posting Request"; IsCreditMemo: Boolean)
    var
        PurchHeader: Record "Purchase Header";
        PurchInvHeader: Record "Purch. Inv. Header";
        PurchCrMemoHeader: Record "Purch. Cr. Memo Hdr.";
        Payload: JsonObject;
        Lines: JsonArray;
        LineToken: JsonToken;
        DocNo: Code[20];
    begin
        if not Payload.ReadFrom(Request.GetPayload()) then
            Error('The request has no valid JSON payload.');
        PurchHeader.Init();
        if IsCreditMemo then
            PurchHeader."Document Type" := PurchHeader."Document Type"::"Credit Memo"
        else
            PurchHeader."Document Type" := PurchHeader."Document Type"::Invoice;
        PurchHeader.Insert(true);
        PurchHeader.Validate("Buy-from Vendor No.", GetCode(Payload, 'vendorNo'));
        if IsCreditMemo then
            PurchHeader.Validate("Vendor Cr. Memo No.", GetText(Payload, 'vendorInvoiceNo'))
        else
            PurchHeader.Validate("Vendor Invoice No.", GetText(Payload, 'vendorInvoiceNo'));
        if GetDate(Payload, 'postingDate') <> 0D then
            PurchHeader.Validate("Posting Date", GetDate(Payload, 'postingDate'));
        if GetDate(Payload, 'documentDate') <> 0D then
            PurchHeader.Validate("Document Date", GetDate(Payload, 'documentDate'));
        // 1.5: the invoice's currency ('' = local currency); BC's exchange rate on the posting date
        if PurchHeader."Currency Code" <> GetCode(Payload, 'currencyCode') then
            PurchHeader.Validate("Currency Code", GetCode(Payload, 'currencyCode'));
        if GetCode(Payload, 'locationCode') <> '' then
            PurchHeader.Validate("Location Code", GetCode(Payload, 'locationCode'));
        if GetDate(Payload, 'dueDate') <> 0D then
            PurchHeader.Validate("Due Date", GetDate(Payload, 'dueDate'));
        if GetBool(Payload, 'onHold') then
            PurchHeader."On Hold" := 'SPH';
        if IsCreditMemo and (GetCode(Payload, 'appliesToDocNo') <> '') then begin
            PurchHeader.Validate("Applies-to Doc. Type", PurchHeader."Applies-to Doc. Type"::Invoice);
            PurchHeader.Validate("Applies-to Doc. No.", GetCode(Payload, 'appliesToDocNo'));
        end;
        PurchHeader.Modify(true);
        SetBillOfEntry(PurchHeader, Payload);
        DocNo := PurchHeader."No.";
        if PurchHeader."Currency Factor" <> 0 then
            Request."Exchange Rate" := Round(1 / PurchHeader."Currency Factor", 0.000001);

        if Payload.Get('lines', LineToken) then
            Lines := LineToken.AsArray();
        foreach LineToken in Lines do
            AddLine(PurchHeader, LineToken.AsObject());

        Request."Document No." := DocNo;
        Request.Status := Request.Status::Created;
        if GetBool(Payload, 'post') then begin
            PurchHeader.Get(PurchHeader."Document Type", DocNo);
            PurchHeader.Receive := false;
            PurchHeader.Ship := false;
            PurchHeader.Invoice := true;
            Codeunit.Run(Codeunit::"Purch.-Post", PurchHeader);
            if IsCreditMemo then begin
                PurchCrMemoHeader.SetRange("Pre-Assigned No.", DocNo);
                PurchCrMemoHeader.FindLast();
                Request."Posted Document No." := PurchCrMemoHeader."No.";
            end else begin
                PurchInvHeader.SetRange("Pre-Assigned No.", DocNo);
                PurchInvHeader.FindLast();
                Request."Posted Document No." := PurchInvHeader."No.";
            end;
            Request."GST Amount" := GstReader.PostedGst(Request."Posted Document No.");
            Request."TDS Amount" := GstReader.PostedTds(Request."Posted Document No.");
            Request.Status := Request.Status::Posted;
        end;
        Request.Modify();
    end;

    local procedure SetBillOfEntry(var PurchHeader: Record "Purchase Header"; Payload: JsonObject)
    var
        RecRef: RecordRef;
        Token: JsonToken;
        Boe: JsonObject;
    begin
        // 1.5 (B6b): import of goods: the Bill of Entry (India GST fields, set by name)
        if not Payload.Get('billOfEntry', Token) then
            exit;
        if not Token.IsObject() then
            exit;
        Boe := Token.AsObject();
        RecRef.GetTable(PurchHeader);
        FieldWriter.ValidateText(RecRef, 'Bill of Entry No.', GetText(Boe, 'no'));
        FieldWriter.ValidateValue(RecRef, 'Bill of Entry Date', GetDate(Boe, 'date'));
        FieldWriter.ValidateValueIfExists(RecRef, 'Bill of Entry Value', GetDecimal(Boe, 'value'));
        RecRef.Modify(true);
        RecRef.SetTable(PurchHeader);
    end;

    local procedure AddLine(var PurchHeader: Record "Purchase Header"; Line: JsonObject)
    var
        PurchLine: Record "Purchase Line";
        RcptLine: Record "Purch. Rcpt. Line";
        GetReceipt: Codeunit "Purch.-Get Receipt";
        Kind: Text;
    begin
        Kind := GetText(Line, 'kind');
        case Kind of
            'receipt':
                begin
                    RcptLine.SetRange("Document No.", GetCode(Line, 'receiptNo'));
                    RcptLine.SetRange("Line No.", GetInteger(Line, 'receiptLineNo'));
                    if not RcptLine.FindFirst() then
                        Error('Receipt %1 line %2 not found in BC.', GetCode(Line, 'receiptNo'), GetInteger(Line, 'receiptLineNo'));
                    GetReceipt.SetPurchHeader(PurchHeader);
                    GetReceipt.CreateInvLines(RcptLine);
                    PurchLine.SetRange("Document Type", PurchHeader."Document Type");
                    PurchLine.SetRange("Document No.", PurchHeader."No.");
                    PurchLine.SetRange("Receipt No.", RcptLine."Document No.");
                    PurchLine.SetRange("Receipt Line No.", RcptLine."Line No.");
                    if not PurchLine.FindLast() then
                        Error('Receipt %1 line %2 has nothing left to invoice in BC.', RcptLine."Document No.", RcptLine."Line No.");
                    if GetDecimal(Line, 'quantity') <> 0 then
                        if GetDecimal(Line, 'quantity') <> PurchLine.Quantity then
                            PurchLine.Validate(Quantity, GetDecimal(Line, 'quantity'));
                    PurchLine.Validate("Direct Unit Cost", GetDecimal(Line, 'directUnitCost'));
                    SetDimensions(PurchLine, Line);
                    PurchLine.Modify(true);
                    SetIndiaFields(PurchLine, Line);
                end;
            'item', 'gl', 'charge':
                begin
                    PurchLine.Init();
                    PurchLine."Document Type" := PurchHeader."Document Type";
                    PurchLine."Document No." := PurchHeader."No.";
                    PurchLine."Line No." := NextLineNo(PurchHeader);
                    case Kind of
                        'item':
                            PurchLine.Validate(Type, PurchLine.Type::Item);
                        'gl':
                            PurchLine.Validate(Type, PurchLine.Type::"G/L Account");
                        'charge':
                            PurchLine.Validate(Type, PurchLine.Type::"Charge (Item)");
                    end;
                    PurchLine.Validate("No.", GetCode(Line, 'no'));
                    if GetText(Line, 'description') <> '' then
                        PurchLine.Description := CopyStr(GetText(Line, 'description'), 1, MaxStrLen(PurchLine.Description));
                    if GetCode(Line, 'locationCode') <> '' then
                        PurchLine.Validate("Location Code", GetCode(Line, 'locationCode'));
                    if Kind = 'charge' then
                        PurchLine.Validate(Quantity, 1)
                    else
                        PurchLine.Validate(Quantity, GetDecimal(Line, 'quantity'));
                    PurchLine.Validate("Direct Unit Cost", GetDecimal(Line, 'directUnitCost'));
                    PurchLine.Insert(true);
                    SetIndiaFields(PurchLine, Line);
                    SetDimensions(PurchLine, Line);
                    PurchLine.Modify(true);
                    if Kind = 'charge' then
                        AssignCharge(PurchLine, Line);
                end;
            else
                Error('Unknown line kind "%1".', Kind);
        end;
    end;

    local procedure SetIndiaFields(var PurchLine: Record "Purchase Line"; Line: JsonObject)
    var
        RecRef: RecordRef;
    begin
        // India GST and TDS app fields, set by name (no dependency on the India apps)
        if (GetText(Line, 'gstGroupCode') = '') and (GetText(Line, 'hsnSacCode') = '') and
           (GetText(Line, 'tdsSection') = '') and (GetText(Line, 'gstAssessableValue') = '')
        then
            exit;
        RecRef.GetTable(PurchLine);
        if GetText(Line, 'gstGroupCode') <> '' then
            FieldWriter.ValidateText(RecRef, 'GST Group Code', GetText(Line, 'gstGroupCode'));
        if GetText(Line, 'hsnSacCode') <> '' then
            FieldWriter.ValidateText(RecRef, 'HSN/SAC Code', GetText(Line, 'hsnSacCode'));
        // 1.5 (B6b): the TDS section (BC calculates the TDS) and, for imports, the values from
        // the Bill of Entry that BC's GST on imports is calculated on
        if GetText(Line, 'tdsSection') <> '' then
            FieldWriter.ValidateText(RecRef, 'TDS Section Code', GetText(Line, 'tdsSection'));
        if GetText(Line, 'gstAssessableValue') <> '' then begin
            FieldWriter.ValidateValue(RecRef, 'GST Assessable Value', GetDecimal(Line, 'gstAssessableValue'));
            FieldWriter.ValidateValue(RecRef, 'Custom Duty Amount', GetDecimal(Line, 'customDutyAmount'));
        end;
        RecRef.Modify(true);
        RecRef.SetTable(PurchLine);
        PurchLine.Get(PurchLine."Document Type", PurchLine."Document No.", PurchLine."Line No.");
    end;

    local procedure SetDimensions(var PurchLine: Record "Purchase Line"; Line: JsonObject)
    begin
        if GetCode(Line, 'dimension1') <> '' then
            PurchLine.Validate("Shortcut Dimension 1 Code", GetCode(Line, 'dimension1'));
        if GetCode(Line, 'dimension2') <> '' then
            PurchLine.Validate("Shortcut Dimension 2 Code", GetCode(Line, 'dimension2'));
    end;

    local procedure AssignCharge(var PurchLine: Record "Purchase Line"; Line: JsonObject)
    var
        Assignment: Record "Item Charge Assignment (Purch)";
        RcptLine: Record "Purch. Rcpt. Line";
        Token: JsonToken;
        Assignments: JsonArray;
        Share: JsonObject;
        NextNo: Integer;
    begin
        if not Line.Get('assignments', Token) then
            exit;
        Assignments := Token.AsArray();
        NextNo := 10000;
        foreach Token in Assignments do begin
            Share := Token.AsObject();
            RcptLine.Get(GetCode(Share, 'receiptNo'), GetInteger(Share, 'receiptLineNo'));
            Assignment.Init();
            Assignment."Document Type" := PurchLine."Document Type";
            Assignment."Document No." := PurchLine."Document No.";
            Assignment."Document Line No." := PurchLine."Line No.";
            Assignment."Line No." := NextNo;
            Assignment."Item Charge No." := PurchLine."No.";
            Assignment."Applies-to Doc. Type" := Assignment."Applies-to Doc. Type"::Receipt;
            Assignment."Applies-to Doc. No." := RcptLine."Document No.";
            Assignment."Applies-to Doc. Line No." := RcptLine."Line No.";
            Assignment."Item No." := RcptLine."No.";
            Assignment.Description := RcptLine.Description;
            Assignment."Unit Cost" := PurchLine."Direct Unit Cost";
            Assignment.Insert(true);
            Assignment.Validate("Qty. to Assign", GetDecimal(Share, 'share'));
            Assignment.Modify(true);
            NextNo += 10000;
        end;
    end;

    local procedure SetPaymentHold(var Request: Record "SP Posting Request")
    var
        Entry: Record "Vendor Ledger Entry";
        Payload: JsonObject;
    begin
        if not Payload.ReadFrom(Request.GetPayload()) then
            Error('The request has no valid JSON payload.');
        Entry.SetRange("Document Type", Entry."Document Type"::Invoice);
        Entry.SetRange("Document No.", GetCode(Payload, 'postedNo'));
        if GetCode(Payload, 'vendorNo') <> '' then
            Entry.SetRange("Vendor No.", GetCode(Payload, 'vendorNo'));
        if not Entry.FindFirst() then
            Error('Posted invoice %1 not found in BC.', GetCode(Payload, 'postedNo'));
        if GetBool(Payload, 'hold') then
            Entry."On Hold" := 'SPH'
        else
            Entry."On Hold" := '';
        Codeunit.Run(Codeunit::"Vend. Entry-Edit", Entry);
        Request."Posted Document No." := Entry."Document No.";
        Request.Status := Request.Status::Done;
        Request.Modify();
    end;

    local procedure NextLineNo(var PurchHeader: Record "Purchase Header"): Integer
    var
        PurchLine: Record "Purchase Line";
    begin
        PurchLine.SetRange("Document Type", PurchHeader."Document Type");
        PurchLine.SetRange("Document No.", PurchHeader."No.");
        if PurchLine.FindLast() then
            exit(PurchLine."Line No." + 10000);
        exit(10000);
    end;

    // ------------------------------------------------------------------ JSON helpers

    local procedure GetText(Obj: JsonObject; Name: Text): Text
    var
        Token: JsonToken;
    begin
        if not Obj.Get(Name, Token) then
            exit('');
        if Token.IsValue() then
            if not Token.AsValue().IsNull() then
                exit(Token.AsValue().AsText());
        exit('');
    end;

    local procedure GetCode(Obj: JsonObject; Name: Text): Code[20]
    begin
        exit(CopyStr(UpperCase(GetText(Obj, Name)), 1, 20));
    end;

    local procedure GetDecimal(Obj: JsonObject; Name: Text): Decimal
    var
        Value: Decimal;
    begin
        if GetText(Obj, Name) = '' then
            exit(0);
        Evaluate(Value, GetText(Obj, Name), 9);  // 9 = XML format: "1234.50"
        exit(Value);
    end;

    local procedure GetInteger(Obj: JsonObject; Name: Text): Integer
    var
        Value: Integer;
    begin
        if GetText(Obj, Name) = '' then
            exit(0);
        Evaluate(Value, GetText(Obj, Name), 9);
        exit(Value);
    end;

    local procedure GetDate(Obj: JsonObject; Name: Text): Date
    var
        Value: Date;
    begin
        if GetText(Obj, Name) = '' then
            exit(0D);
        Evaluate(Value, GetText(Obj, Name), 9);  // "2026-12-17"
        exit(Value);
    end;

    local procedure GetBool(Obj: JsonObject; Name: Text): Boolean
    begin
        exit(LowerCase(GetText(Obj, Name)) in ['true', '1', 'yes']);
    end;

    var
        FieldWriter: Codeunit "SP Field Writer";
        GstReader: Codeunit "SP GST Reader";
}
