from django.conf import settings
from django.utils import timezone
import time
import logging

logger = logging.getLogger(__name__)


ATTENDANCE_CONTRACT_ABI = [
    {
        'inputs': [
            {'internalType': 'string', 'name': 'sessionId', 'type': 'string'},
            {'internalType': 'string', 'name': 'studentIdHash', 'type': 'string'},
            {'internalType': 'bytes32', 'name': 'recordHash', 'type': 'bytes32'},
        ],
        'name': 'recordAttendance',
        'outputs': [],
        'stateMutability': 'nonpayable',
        'type': 'function',
    },
    {
        'inputs': [
            {'internalType': 'string', 'name': 'sessionId', 'type': 'string'},
            {'internalType': 'string', 'name': 'studentIdHash', 'type': 'string'},
        ],
        'name': 'verifyAttendance',
        'outputs': [
            {'internalType': 'bytes32', 'name': '', 'type': 'bytes32'},
            {'internalType': 'uint256', 'name': '', 'type': 'uint256'},
            {'internalType': 'bool', 'name': '', 'type': 'bool'},
        ],
        'stateMutability': 'view',
        'type': 'function',
    },
]


def _get_web3():
    from web3 import Web3

    rpc_url = getattr(settings, 'GANACHE_RPC_URL', '')
    if not rpc_url:
        raise RuntimeError('GANACHE_RPC_URL is not configured')

    web3 = Web3(Web3.HTTPProvider(rpc_url))
    if not web3.is_connected():
        raise RuntimeError(f'Cannot connect to blockchain RPC at {rpc_url}')
    return web3


def _get_contract(web3):
    if not settings.CONTRACT_ADDRESS:
        raise RuntimeError('CONTRACT_ADDRESS is not configured')
    return web3.eth.contract(
        address=web3.to_checksum_address(settings.CONTRACT_ADDRESS),
        abi=ATTENDANCE_CONTRACT_ABI,
    )


def anchor_attendance_hash(session_id, student_id_hash, record_hash, attendance_record=None):
    """Anchor an attendance record to the blockchain with retry/backoff.

    Configurable via settings:
    - ANCHOR_MAX_ATTEMPTS (int, default 5)
    - ANCHOR_BACKOFF_BASE (float seconds, default 1.0)
    """
    web3 = _get_web3()
    contract = _get_contract(web3)

    if not settings.SERVER_WALLET_ADDRESS or not settings.SERVER_WALLET_PRIVATE_KEY:
        raise RuntimeError('Server wallet credentials are not configured')

    account = web3.eth.account.from_key(settings.SERVER_WALLET_PRIVATE_KEY)
    sender = web3.to_checksum_address(settings.SERVER_WALLET_ADDRESS)
    if account.address.lower() != sender.lower():
        raise RuntimeError('SERVER_WALLET_ADDRESS does not match SERVER_WALLET_PRIVATE_KEY')

    max_attempts = getattr(settings, 'ANCHOR_MAX_ATTEMPTS', 5)
    backoff_base = getattr(settings, 'ANCHOR_BACKOFF_BASE', 1.0)

    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            nonce = web3.eth.get_transaction_count(sender)
            gas_price = web3.eth.gas_price
            tx = contract.functions.recordAttendance(
                str(session_id),
                str(student_id_hash),
                bytes.fromhex(record_hash),
            ).build_transaction(
                {
                    'from': sender,
                    'nonce': nonce,
                    'gasPrice': gas_price,
                }
            )
            if 'gas' not in tx:
                tx['gas'] = web3.eth.estimate_gas(tx)

            signed_tx = web3.eth.account.sign_transaction(tx, private_key=settings.SERVER_WALLET_PRIVATE_KEY)
            tx_hash = web3.eth.send_raw_transaction(signed_tx.raw_transaction)
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash)

            result = {
                'tx_hash': tx_hash.hex(),
                'block_number': receipt.blockNumber,
                'anchored_at': timezone.now().isoformat(),
                'success': receipt.status == 1,
            }

            if attendance_record is not None:
                attendance_record.blockchain_tx_hash = result['tx_hash']
                attendance_record.is_verified = receipt.status == 1
                attendance_record.save(update_fields=['blockchain_tx_hash', 'is_verified'])

            return result

        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Anchoring attempt %d/%d failed for session=%s student=%s: %s",
                attempt,
                max_attempts,
                session_id,
                student_id_hash,
                str(exc),
            )
            if attempt < max_attempts:
                sleep_for = backoff_base * (2 ** (attempt - 1))
                time.sleep(sleep_for)

    # All attempts failed
    logger.error("All anchoring attempts failed for session=%s student=%s", session_id, student_id_hash)
    if attendance_record is not None:
        attendance_record.blockchain_tx_hash = None
        attendance_record.is_verified = False
        attendance_record.save(update_fields=['blockchain_tx_hash', 'is_verified'])

    raise last_exc


def verify_attendance_hash(session_id, student_id_hash):
    web3 = _get_web3()
    contract = _get_contract(web3)
    record_hash, timestamp, exists = contract.functions.verifyAttendance(
        str(session_id),
        str(student_id_hash),
    ).call()
    return {
        'record_hash': record_hash.hex(),
        'timestamp': timestamp,
        'exists': exists,
    }
