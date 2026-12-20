//! A minimal Solana program: it adds two numbers passed in the instruction
//! data and writes the sum into a caller-provided account.
//!
//! This is a Solana program, not an EVM contract. It has no storage of its
//! own, no constructor and no ABI in the Ethereum sense: an instruction is a
//! byte buffer and a list of accounts, which is exactly what chainlab builds.

use solana_program::{
    account_info::{next_account_info, AccountInfo},
    entrypoint,
    entrypoint::ProgramResult,
    msg,
    program_error::ProgramError,
    pubkey::Pubkey,
};

entrypoint!(process_instruction);

pub fn process_instruction(
    _program_id: &Pubkey,
    accounts: &[AccountInfo],
    instruction_data: &[u8],
) -> ProgramResult {
    let accounts_iter = &mut accounts.iter();
    let target = next_account_info(accounts_iter)?;

    if instruction_data.len() != 16 {
        msg!("expected two little-endian u64 values, 16 bytes");
        return Err(ProgramError::InvalidInstructionData);
    }
    let a = u64::from_le_bytes(instruction_data[0..8].try_into().unwrap());
    let b = u64::from_le_bytes(instruction_data[8..16].try_into().unwrap());
    let sum = a.checked_add(b).ok_or(ProgramError::InvalidInstructionData)?;

    msg!("chainlab-example: {} + {} = {}", a, b, sum);

    let mut data = target.try_borrow_mut_data()?;
    if data.len() < 8 {
        return Err(ProgramError::AccountDataTooSmall);
    }
    data[0..8].copy_from_slice(&sum.to_le_bytes());
    Ok(())
}
