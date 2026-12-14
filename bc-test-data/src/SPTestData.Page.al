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
            action(CreateTestData)
            {
                ApplicationArea = All;
                Caption = 'Create test data';
                Image = CreateDocuments;
                ToolTip = 'Creates the test vendors, bank accounts, items, purchase orders and goods receipts. Safe to run again: existing records are skipped.';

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
            actionref(CheckPrerequisites_Promoted; CheckPrerequisites) { }
            actionref(CreateTestData_Promoted; CreateTestData) { }
        }
    }

    trigger OnOpenPage()
    begin
        IntroTxt := 'Creates the Smart Payables test scenarios in this company: 3 vendors with GSTINs and bank accounts, ' +
            '4 items with HSN/SAC codes, 4 purchase orders and 4 goods receipts. ' +
            'First run "Check prerequisites", fix anything it reports, then run "Create test data".';
    end;

    var
        TestDataMgt: Codeunit "SP Test Data Mgt.";
        IntroTxt: Text;
        ResultTxt: Text;
        ConfirmQst: Label 'Create Smart Payables test data in company %1?', Comment = '%1 = company name';
}
