page 50130 "SP Item Unit of Measure API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/itemUnitsOfMeasure
    // 1.2 (B2): an item's units and how many base units each holds (e.g. MT = 1000 KG), so an
    // invoice billed in tonnes can be matched to a PO in kilograms.
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'itemUnitOfMeasure';
    EntitySetName = 'itemUnitsOfMeasure';
    SourceTable = "Item Unit of Measure";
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
                field(itemNumber; Rec."Item No.") { }
                field(code; Rec.Code) { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }
}
