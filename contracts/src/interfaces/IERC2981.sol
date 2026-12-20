// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @notice EIP-2981 royalty standard. The marketplace asks the NFT contract
/// what it owes the creator instead of hardcoding a number.
interface IERC2981 {
    function royaltyInfo(uint256 tokenId, uint256 salePrice)
        external
        view
        returns (address receiver, uint256 royaltyAmount);
}
