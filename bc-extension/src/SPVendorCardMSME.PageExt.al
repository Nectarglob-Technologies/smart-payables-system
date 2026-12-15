pageextension 50120 "SP Vendor Card MSME" extends "Vendor Card"
{
    layout
    {
        addlast(content)
        {
            group(SPMsme)
            {
                Caption = 'MSME and e-invoicing (Smart Payables)';

                field("SP MSME Category"; Rec."SP MSME Category")
                {
                    ApplicationArea = All;
                    ToolTip = 'Specifies the Udyam category. Micro and small vendors must be paid within 45 days (15 without a written agreement).';
                }
                field("SP Udyam No."; Rec."SP Udyam No.")
                {
                    ApplicationArea = All;
                    ToolTip = 'Specifies the Udyam registration number, e.g. UDYAM-MH-26-0011122.';
                }
                field("SP MSME Activity"; Rec."SP MSME Activity")
                {
                    ApplicationArea = All;
                    ToolTip = 'Specifies the activity. Traders are not covered by the MSME payment rule.';
                }
                field("SP MSME Written Agreement"; Rec."SP MSME Written Agreement")
                {
                    ApplicationArea = All;
                    ToolTip = 'Specifies whether a written payment agreement exists (up to 45 days; otherwise 15 days).';
                }
                field("SP E-Invoice Applicable"; Rec."SP E-Invoice Applicable")
                {
                    ApplicationArea = All;
                    ToolTip = 'Specifies whether this vendor must issue e-invoices (IRN and signed QR code).';
                }
            }
        }
    }
}
