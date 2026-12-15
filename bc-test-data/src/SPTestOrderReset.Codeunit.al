codeunit 50101 "SP Test Order Reset"
{
    // 1.3: removes ONE Smart Payables test order (Vendor Order No. starting SP-TEST-): undoes its
    // posted receipts, reopens it and deletes it. Run with Codeunit.Run, so a failure only stops
    // this order. Sandbox only (checked by the caller).
    TableNo = "Purchase Header";

    trigger OnRun()
    var
        PurchaseHeader: Record "Purchase Header";
        PurchRcptLine: Record "Purch. Rcpt. Line";
        UndoPurchRcptLine: Codeunit "Undo Purchase Receipt Line";
        ReleasePurchDoc: Codeunit "Release Purchase Document";
    begin
        PurchaseHeader.Get(Rec."Document Type", Rec."No.");
        if CopyStr(PurchaseHeader."Vendor Order No.", 1, 8) <> 'SP-TEST-' then
            Error('Order %1 is not a Smart Payables test order.', PurchaseHeader."No.");

        PurchRcptLine.SetRange("Order No.", PurchaseHeader."No.");
        PurchRcptLine.SetRange(Correction, false);
        PurchRcptLine.SetFilter(Quantity, '>0');
        if not PurchRcptLine.IsEmpty() then begin
            UndoPurchRcptLine.SetHideDialog(true);
            UndoPurchRcptLine.Run(PurchRcptLine);
        end;

        PurchaseHeader.Get(Rec."Document Type", Rec."No.");
        if PurchaseHeader.Status <> PurchaseHeader.Status::Open then
            ReleasePurchDoc.Reopen(PurchaseHeader);
        PurchaseHeader.Delete(true);
    end;
}
