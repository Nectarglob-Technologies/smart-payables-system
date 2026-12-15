page 50127 "SP Purchase Receipt Line API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/purchaseReceiptLines
    // orderNumber + orderLineNo link each GRN line to its PO line (three-way matching).
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'purchaseReceiptLine';
    EntitySetName = 'purchaseReceiptLines';
    SourceTable = "Purch. Rcpt. Line";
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
                field(documentNumber; Rec."Document No.") { }
                field(lineNo; Rec."Line No.") { }
                field(orderNumber; Rec."Order No.") { }
                field(orderLineNo; Rec."Order Line No.") { }
                field(itemNumber; ItemNumber) { }
                field(description; Rec.Description) { }
                field(unitOfMeasure; Rec."Unit of Measure Code") { }
                field(quantity; Rec.Quantity) { }
                field(quantityInvoiced; Rec."Quantity Invoiced") { }
                field(directUnitCost; Rec."Direct Unit Cost") { }
                // B0: where the goods go and the two global dimensions (e.g. Division)
                field(locationCode; Rec."Location Code") { }
                field(shortcutDimension1Code; Rec."Shortcut Dimension 1 Code") { }
                field(shortcutDimension2Code; Rec."Shortcut Dimension 2 Code") { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        ItemNumber := '';
        if Rec.Type = Rec.Type::Item then
            ItemNumber := Rec."No.";
    end;

    var
        ItemNumber: Code[20];
}
