tableextension 50120 "SP Vendor MSME" extends Vendor
{
    // B0: what Smart Payables needs about a vendor that standard BC doesn't keep.
    // Filled in on the vendor card (group "MSME and e-invoicing"); read by the vendor API.
    fields
    {
        field(50120; "SP MSME Category"; Enum "SP MSME Category")
        {
            Caption = 'MSME Category';
            DataClassification = CustomerContent;
        }
        field(50121; "SP Udyam No."; Text[30])
        {
            Caption = 'Udyam Registration No.';
            DataClassification = CustomerContent;
        }
        field(50122; "SP MSME Activity"; Enum "SP MSME Activity")
        {
            Caption = 'MSME Activity';
            DataClassification = CustomerContent;
        }
        field(50123; "SP MSME Written Agreement"; Boolean)
        {
            Caption = 'Written Payment Agreement';
            DataClassification = CustomerContent;
        }
        field(50124; "SP E-Invoice Applicable"; Boolean)
        {
            Caption = 'E-Invoice Applicable';
            DataClassification = CustomerContent;
        }
    }
}
