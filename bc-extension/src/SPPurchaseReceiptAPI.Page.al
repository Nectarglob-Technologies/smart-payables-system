page 50126 "SP Purchase Receipt API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/purchaseReceipts   (posted receipts = GRNs)
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'purchaseReceipt';
    EntitySetName = 'purchaseReceipts';
    SourceTable = "Purch. Rcpt. Header";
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
                field(orderNumber; Rec."Order No.") { }
                field(postingDate; Rec."Posting Date") { }
                field(vendorShipmentNo; Rec."Vendor Shipment No.") { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }
}
