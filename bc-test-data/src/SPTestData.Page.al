page 50100 "SP Test Data"
{
    Caption = 'Smart Payables Test Data';
    PageType = Card;
    UsageCategory = Tasks;
    ApplicationArea = All;
    InsertAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            group(About)
            {
                Caption = 'Sandbox only';
                field(Intro; IntroTxt)
                {
                    ApplicationArea = All;
                    ShowCaption = false;
                    MultiLine = true;
                    Editable = false;
                }
            }
            group(LastResult)
            {
                Caption = 'Last result';
                field(Result; ResultTxt)
                {
                    ApplicationArea = All;
                    ShowCaption = false;
                    MultiLine = true;
                    Editable = false;
                }
            }
        }
    }

    actions
    {
        area(Processing)
        {
            action(PrepareSetup)
            {
                ApplicationArea = All;
                Caption = 'Prepare setup';
                Image = Setup;
                ToolTip = 'Creates the missing setup by code: units of measure, GST groups, HSN/SAC codes, a freight G/L account, and turns on typed numbers for vendors, items and purchase orders. GST rates stay manual.';

                trigger OnAction()
                begin
                    if not Confirm(PrepareQst, false, CompanyName()) then
                        exit;
                    ResultTxt := TestDataMgt.PrepareSetup();
                end;
            }
            action(CheckPrerequisites)
            {
                ApplicationArea = All;
                Caption = 'Check prerequisites';
                Image = TestReport;
                ToolTip = 'Checks units of measure, states, GST groups, HSN/SAC codes, the company GSTIN and number series.';

                trigger OnAction()
                begin
                    ResultTxt := TestDataMgt.CheckPrerequisites();
                end;
            }
            action(RedoTestOrders)
            {
                ApplicationArea = All;
                Caption = 'Redo test orders';
                Image = Recalculate;
                ToolTip = 'Undoes the receipts of the test orders A-F and H-J, deletes those orders and creates them again on location PUNE (so BC calculates GST), numbered PO-1001 ... PO-1010. Only touches orders marked SP-TEST-. Scenario G stays (its invoice is posted).';

                trigger OnAction()
                begin
                    if not Confirm(RedoQst, false, CompanyName()) then
                        exit;
                    ResultTxt := TestDataMgt.RedoTestOrders();
                end;
            }
            action(CreateTestData)
            {
                ApplicationArea = All;
                Caption = 'Create test data';
                Image = CreateDocuments;
                ToolTip = 'Creates or completes the test vendors, bank accounts, items, purchase orders and goods receipts. Safe to run again: existing records are skipped.';

                trigger OnAction()
                begin
                    if not Confirm(ConfirmQst, false, CompanyName()) then
                        exit;
                    ResultTxt := TestDataMgt.CreateTestData();
                end;
            }
        }
        area(Promoted)
        {
            actionref(PrepareSetup_Promoted; PrepareSetup) { }
            actionref(CheckPrerequisites_Promoted; CheckPrerequisites) { }
            actionref(CreateTestData_Promoted; CreateTestData) { }
            actionref(RedoTestOrders_Promoted; RedoTestOrders) { }
        }
    }

    trigger OnOpenPage()
    begin
        IntroTxt := 'Creates the Smart Payables test scenarios in this company (version 1.3 = the same data as the fake BC, on location PUNE): ' +
            '5 vendors with GSTINs, bank accounts, payment terms and MSME details, 6 items with HSN/SAC codes, ' +
            '10 purchase orders (scenarios A-J, PO-1001 ... PO-1010) and their goods receipts. Safe to run again: what exists is skipped. ' +
            'Order: 1) "Prepare setup" (creates the missing setup by code), 2) add the GST rates it lists by hand, ' +
            '3) "Check prerequisites", 4) "Create test data".';
    end;

    var
        TestDataMgt: Codeunit "SP Test Data Mgt.";
        IntroTxt: Text;
        ResultTxt: Text;
        PrepareQst: Label 'Create the missing Smart Payables test setup in company %1? (GST groups, HSN/SAC codes, a freight G/L account, units of measure, and typed numbers for vendors, items and purchase orders.)', Comment = '%1 = company name';
        RedoQst: Label 'Undo the receipts of the Smart Payables test orders (A-F, H-J) in company %1, delete those orders and create them again on location PUNE?', Comment = '%1 = company name';
        ConfirmQst: Label 'Create Smart Payables test data in company %1?', Comment = '%1 = company name';
}
