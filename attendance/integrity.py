"""
Attendance Integrity Verification Module

Provides functions to verify attendance record integrity by comparing:
1. Database hash
2. Recalculated hash (from current DB values)
3. Blockchain hash (from smart contract)
"""

import hashlib
import json
from django.utils import timezone
from attendance.models import AttendanceRecord, BlockchainLog
from blockchain_integration.services import verify_attendance_hash


def _calculate_record_hash(record):
    """
    Recalculate the SHA-256 hash for an attendance record based on current DB values.
    Uses the same logic as SubmitAttendanceView to ensure consistency.
    """
    payload = {
        'session_id': str(record.session.id),
        'student_id_hash': hashlib.sha256(f'student:{record.student.id}'.encode('utf-8')).hexdigest(),
        'course_id': str(record.course.id),
        'student_id': str(record.student.id),
        'location_lat': record.location_lat,
        'location_lng': record.location_lng,
        'device_fingerprint': record.device_fingerprint,
        'submitted_at': record.submitted_at.isoformat(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def verify_record_integrity(record_id):
    """
    Verify integrity of a single attendance record.
    
    Returns dict with:
    {
        'record_id': str,
        'student_username': str,
        'session_id': str,
        'submitted_at': ISO datetime,
        'database_hash': hex string,
        'recalculated_hash': hex string,
        'blockchain_hash': hex string or None,
        'blockchain_exists': bool,
        'blockchain_block_number': int or None,
        'blockchain_timestamp': int or None,
        'integrity_status': 'INTACT' | 'TAMPERED' | 'OUT_OF_SYNC' | 'MISSING' | 'ERROR',
        'tampering_detected': bool,
        'message': str,
        'details': {}
    }
    """
    record = None
    try:
        record = AttendanceRecord.objects.select_related(
            'student', 'session', 'course'
        ).get(id=record_id)
    except AttendanceRecord.DoesNotExist:
        return {
            'record_id': str(record_id),
            'integrity_status': 'ERROR',
            'tampering_detected': False,
            'message': 'Record not found',
            'checks': {
                'database_vs_recalculated': 'UNKNOWN',
                'database_vs_blockchain': 'UNKNOWN',
                'blockchain_exists': False,
            },
            'current_values': {},
            'details': {'error': 'AttendanceRecord with this ID does not exist'},
        }

    try:
        # 1. Get database hash
        database_hash = record.blockchain_hash

        # 2. Recalculate hash from current DB values
        recalculated_hash = _calculate_record_hash(record)

        # 3. Query blockchain for original hash
        student_id_hash = hashlib.sha256(f'student:{record.student.id}'.encode('utf-8')).hexdigest()
        blockchain_result = verify_attendance_hash(str(record.session.id), student_id_hash)
        blockchain_hash = blockchain_result['record_hash']
        blockchain_exists = blockchain_result['exists']
        blockchain_timestamp = blockchain_result['timestamp']

        # 4. Get BlockchainLog if available
        blockchain_log = None
        try:
            blockchain_log = BlockchainLog.objects.get(attendance_record=record)
        except BlockchainLog.DoesNotExist:
            pass

        # 5. Determine integrity status
        integrity_status = 'INTACT'
        tampering_detected = False
        message = 'Record integrity verified.'
        details = {
            'blockchain_status': blockchain_log.status if blockchain_log else 'UNKNOWN',
        }
        checks = {
            'database_vs_recalculated': 'MATCH' if recalculated_hash == database_hash else 'MISMATCH',
            'database_vs_blockchain': 'MATCH' if blockchain_exists and database_hash == blockchain_hash else ('MISMATCH' if blockchain_exists else 'UNKNOWN'),
            'blockchain_exists': blockchain_exists,
        }
        current_values = {
            'session_id': str(record.session.id),
            'student_id': str(record.student.id),
            'course_id': str(record.course.id),
            'submitted_at': record.submitted_at.isoformat(),
            'location_lat': record.location_lat,
            'location_lng': record.location_lng,
            'device_fingerprint': record.device_fingerprint,
        }

        if not blockchain_exists:
            integrity_status = 'MISSING'
            tampering_detected = True
            message = 'Record not found on blockchain. Anchoring may have failed.'
            details['blockchain_status'] = blockchain_log.status if blockchain_log else 'UNKNOWN'

        elif recalculated_hash != database_hash:
            integrity_status = 'TAMPERED'
            tampering_detected = True
            message = 'Database record was modified after submission (database hash mismatch).'
            details['modified_fields'] = 'Current database values no longer produce the stored hash. Compare current_values with the values used when the record was submitted.'

        elif database_hash != blockchain_hash:
            integrity_status = 'OUT_OF_SYNC'
            tampering_detected = True
            message = 'Database and blockchain hashes do not match. Integrity compromised.'
            details['sync_issue'] = 'Database hash != Blockchain hash'

        # If all match, status is already INTACT

        return {
            'record_id': str(record.id),
            'student_username': record.student.username,
            'student_id': str(record.student.id),
            'session_id': str(record.session.id),
            'course_id': str(record.course.id),
            'submitted_at': record.submitted_at.isoformat(),
            'signed_out_at': record.signed_out_at.isoformat() if record.signed_out_at else None,
            'database_hash': database_hash,
            'recalculated_hash': recalculated_hash,
            'blockchain_hash': blockchain_hash,
            'blockchain_exists': blockchain_exists,
            'blockchain_block_number': blockchain_log.block_number if blockchain_log else None,
            'blockchain_tx_hash': blockchain_log.tx_hash if blockchain_log else None,
            'blockchain_timestamp': blockchain_timestamp,
            'blockchain_status': blockchain_log.status if blockchain_log else 'UNKNOWN',
            'integrity_status': integrity_status,
            'tampering_detected': tampering_detected,
            'message': message,
            'checks': checks,
            'current_values': current_values,
            'details': details,
        }

    except Exception as e:
        database_hash = getattr(record, 'blockchain_hash', None) if record else None
        recalculated_hash = None
        current_values = {}
        blockchain_log = None

        if record is not None:
            try:
                recalculated_hash = _calculate_record_hash(record)
            except Exception:
                recalculated_hash = None

            current_values = {
                'session_id': str(record.session.id) if getattr(record, 'session', None) else None,
                'student_id': str(record.student.id) if getattr(record, 'student', None) else None,
                'course_id': str(record.course.id) if getattr(record, 'course', None) else None,
                'submitted_at': record.submitted_at.isoformat() if record.submitted_at else None,
                'location_lat': record.location_lat,
                'location_lng': record.location_lng,
                'device_fingerprint': record.device_fingerprint,
            }
            try:
                blockchain_log = BlockchainLog.objects.get(attendance_record=record)
            except BlockchainLog.DoesNotExist:
                blockchain_log = None
            except Exception:
                blockchain_log = None

        local_hash_check = None
        if recalculated_hash and database_hash:
            local_hash_check = 'MATCH' if recalculated_hash == database_hash else 'MISMATCH'

        if record is not None and local_hash_check == 'MISMATCH':
            integrity_status = 'TAMPERED'
            tampering_detected = True
            message = 'Database record was modified after submission. Blockchain verification is unavailable, so blockchain hash could not be checked.'
        elif record is not None and local_hash_check == 'MATCH':
            integrity_status = 'BLOCKCHAIN_UNAVAILABLE'
            tampering_detected = False
            message = 'Local database hash check passed, but blockchain verification is unavailable.'
        else:
            integrity_status = 'ERROR'
            tampering_detected = False
            message = f'Error verifying record against blockchain: {str(e)}'

        return {
            'record_id': str(record.id) if record else str(record_id),
            'student_username': record.student.username if record and getattr(record, 'student', None) else None,
            'student_id': str(record.student.id) if record and getattr(record, 'student', None) else None,
            'session_id': str(record.session.id) if record and getattr(record, 'session', None) else None,
            'course_id': str(record.course.id) if record and getattr(record, 'course', None) else None,
            'submitted_at': record.submitted_at.isoformat() if record and record.submitted_at else None,
            'signed_out_at': record.signed_out_at.isoformat() if record and record.signed_out_at else None,
            'database_hash': database_hash,
            'recalculated_hash': recalculated_hash,
            'blockchain_hash': None,
            'blockchain_exists': None,
            'blockchain_block_number': blockchain_log.block_number if blockchain_log else None,
            'blockchain_tx_hash': blockchain_log.tx_hash if blockchain_log else None,
            'blockchain_timestamp': None,
            'blockchain_status': blockchain_log.status if blockchain_log else 'UNKNOWN',
            'integrity_status': integrity_status,
            'tampering_detected': tampering_detected,
            'message': message,
            'checks': {
                'database_vs_recalculated': local_hash_check or 'UNKNOWN',
                'database_vs_blockchain': 'UNKNOWN',
                'blockchain_exists': None,
            },
            'current_values': current_values,
            'details': {'blockchain_error': str(e), 'error_type': type(e).__name__},
        }


def verify_records_batch(record_ids=None, session_id=None, course_id=None, limit=100):
    """
    Verify integrity of multiple records at once.
    
    Args:
        record_ids: List of specific record IDs to verify
        session_id: Verify all records in a session
        course_id: Verify all records in a course
        limit: Maximum number of records to process (default 100)
    
    Returns dict with:
    {
        'total_checked': int,
        'intact': int,
        'tampered': int,
        'out_of_sync': int,
        'missing': int,
        'errors': int,
        'records': [list of verify_record_integrity results],
        'summary': {
            'tampering_detected': bool,
            'all_intact': bool,
            'summary_message': str,
        }
    }
    """
    # Build query
    query = AttendanceRecord.objects.all()

    if record_ids:
        record_ids = [record_id.strip() for record_id in record_ids if str(record_id).strip()]
        if not record_ids:
            record_ids = None

    if record_ids:
        query = query.filter(id__in=record_ids)
    elif session_id:
        query = query.filter(session_id=session_id)
    elif course_id:
        query = query.filter(course_id=course_id)
    else:
        # If no filter specified, return error
        return {
            'total_checked': 0,
            'intact': 0,
            'tampered': 0,
            'out_of_sync': 0,
            'missing': 0,
            'errors': 0,
            'blockchain_unavailable': 0,
            'records': [],
            'summary': {
                'tampering_detected': False,
                'all_intact': False,
                'summary_message': 'No filter criteria provided. Specify record_ids, session_id, or course_id.',
            }
        }

    # Apply limit
    records = query[:limit]

    results = []
    stats = {
        'intact': 0,
        'tampered': 0,
        'out_of_sync': 0,
        'missing': 0,
        'errors': 0,
        'blockchain_unavailable': 0,
    }

    for record in records:
        result = verify_record_integrity(record.id)
        results.append(result)
        status = result.get('integrity_status', 'ERROR')
        stats[status.lower()] = stats.get(status.lower(), 0) + 1

    tampering_found = stats['tampered'] > 0 or stats['out_of_sync'] > 0
    all_intact = stats['intact'] == len(results) and stats['errors'] == 0 and stats['blockchain_unavailable'] == 0

    summary_message = f"Verified {len(results)} records: "
    parts = []
    if stats['intact'] > 0:
        parts.append(f"{stats['intact']} intact")
    if stats['tampered'] > 0:
        parts.append(f"{stats['tampered']} tampered ⚠️")
    if stats['out_of_sync'] > 0:
        parts.append(f"{stats['out_of_sync']} out of sync ⚠️")
    if stats['missing'] > 0:
        parts.append(f"{stats['missing']} missing")
    if stats['errors'] > 0:
        parts.append(f"{stats['errors']} errors")
    if stats['blockchain_unavailable'] > 0:
        parts.append(f"{stats['blockchain_unavailable']} blockchain unavailable")
    summary_message += ", ".join(parts) if parts else "No records found"

    return {
        'total_checked': len(results),
        'intact': stats['intact'],
        'tampered': stats['tampered'],
        'out_of_sync': stats['out_of_sync'],
        'missing': stats['missing'],
        'errors': stats['errors'],
        'blockchain_unavailable': stats['blockchain_unavailable'],
        'records': results,
        'summary': {
            'tampering_detected': tampering_found,
            'all_intact': all_intact,
            'summary_message': summary_message,
        }
    }
