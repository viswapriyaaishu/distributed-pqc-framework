from solana.rpc.api import Client
from solders.signature import Signature

RPC_URL = "http://127.0.0.1:8899"
TRANSACTION_SIGNATURE = "5ExtLC4v2yEq2HMA862oFKDPY9jwH33yybz1Pr9FPwSmQM415WEhqG9MWNb4XQr1tE3dLW6h8kGTGzFUPKFuedxu"

client = Client(RPC_URL)

version = client.get_version()
print("Validator version:", version.value)

signature = Signature.from_string(TRANSACTION_SIGNATURE)
response = client.get_transaction(
    signature,
    encoding="json",
    max_supported_transaction_version=0,
)

if response.value is None:
    print("Transaction not found on this validator.")
else:
    tx = response.value
    print("Transaction found:", True)
    print("Slot:", tx.slot)
    print("Transaction error:", tx.transaction.meta.err)
    print("Fee (lamports):", tx.transaction.meta.fee)
