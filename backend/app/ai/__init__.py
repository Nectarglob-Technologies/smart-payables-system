"""OCR / AI extraction behind one interface.

fake.py       reads the sample invoices (AI_PROVIDER=fake): free, offline, used by tests
azure_di.py   Azure AI Document Intelligence Layout (AI_PROVIDER=azure, A4d)
interpret.py  turns Azure's Layout result into our fields (GST rules; no Azure needed to test)
"""
