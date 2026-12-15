page 50125 "SP Purchase Order Line API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/purchaseOrderLines   (order lines only)
    // quantityReceived - quantityInvoiced = what an invoice can still be matched to.
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'purchaseOrderLine';
    EntitySetName = 'purchaseOrderLines';
    SourceTable = "Purchase Line";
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
                field(documentNumber; Rec."Document No.") { }
                field(lineNo; Rec."Line No.") { }
                field(lineType; LineTypeText) { }
                field(itemNumber; ItemNumber) { }
                field(glAccountNumber; GLAccountNumber) { }
                field(description; Rec.Description) { }
                field(unitOfMeasure; Rec."Unit of Measure Code") { }
                field(quantity; Rec.Quantity) { }
                field(quantityReceived; Rec."Quantity Received") { }
                field(quantityInvoiced; Rec."Quantity Invoiced") { }
                field(directUnitCost; Rec."Direct Unit Cost") { }
                field(lineDiscountPercent; Rec."Line Discount %") { }
                field(hsnSacCode; HsnSacCode) { }
                field(gstGroupCode; GstGroupCode) { }
                field(expectedReceiptDate; Rec."Expected Receipt Date") { }
                // B0: where the goods go and the two global dimensions (e.g. Division)
                field(locationCode; Rec."Location Code") { }
                field(shortcutDimension1Code; Rec."Shortcut Dimension 1 Code") { }
                field(shortcutDimension2Code; Rec."Shortcut Dimension 2 Code") { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        RecRef: RecordRef;
    begin
        LineTypeText := Format(Rec.Type); // "Item", "G/L Account", ... ; comment lines are blank
        ItemNumber := '';
        GLAccountNumber := '';
        if Rec.Type = Rec.Type::Item then
            ItemNumber := Rec."No.";
        if Rec.Type = Rec.Type::"G/L Account" then
            GLAccountNumber := Rec."No.";
        RecRef.GetTable(Rec);
        HsnSacCode := FieldReader.GetText(RecRef, 'HSN/SAC Code');
        GstGroupCode := FieldReader.GetText(RecRef, 'GST Group Code');
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        LineTypeText: Text;
        ItemNumber: Code[20];
        GLAccountNumber: Code[20];
        HsnSacCode: Text;
        GstGroupCode: Text;
}
