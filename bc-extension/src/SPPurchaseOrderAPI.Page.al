page 50124 "SP Purchase Order API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/purchaseOrders   (orders only)
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'purchaseOrder';
    EntitySetName = 'purchaseOrders';
    SourceTable = "Purchase Header";
    SourceTableView = where("Document Type" = const(Order));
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
                field(vendorNumber; Rec."Buy-from Vendor No.") { }
                field(vendorOrderNo; Rec."Vendor Order No.") { }
                field(orderDate; Rec."Order Date") { }
                field(status; StatusText) { }
                field(currencyCode; Rec."Currency Code") { }
                field(amountExcludingTax; Rec.Amount) { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        Rec.CalcFields(Amount);
        StatusText := Format(Rec.Status); // "Open", "Released", "Pending Approval", ...
    end;

    var
        StatusText: Text;
}
