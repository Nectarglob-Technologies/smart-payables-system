page 50128 "SP Posted Purch. Invoice API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/postedPurchaseInvoices
    // B0: every posted purchase invoice (delta reads use lastModifiedDateTime).
    // Source: the vendor ledger (what Smart Payables needs for MSME payment deadlines).
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'postedPurchaseInvoice';
    EntitySetName = 'postedPurchaseInvoices';
    SourceTable = "Vendor Ledger Entry";
    SourceTableView = where("Document Type" = const(Invoice));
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
                field(number; Rec."Document No.") { }
                field(vendorNumber; Rec."Vendor No.") { }
                field(vendorInvoiceNo; Rec."External Document No.") { }
                field(postingDate; Rec."Posting Date") { }
                field(dueDate; Rec."Due Date") { }
                field(amountIncludingTax; AmountIncludingTax) { }
                field(remainingAmount; RemainingAmount) { }
                field(closed; Closed) { }
                field(lastPaymentDate; LastPaymentDate) { }
                field(onHold; Rec."On Hold") { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        LedgerReader.Read(Rec, AmountIncludingTax, RemainingAmount, LastPaymentDate);
        Closed := not Rec.Open;
    end;

    var
        LedgerReader: Codeunit "SP Ledger Reader";
        AmountIncludingTax: Decimal;
        RemainingAmount: Decimal;
        Closed: Boolean;
        LastPaymentDate: Date;
}
