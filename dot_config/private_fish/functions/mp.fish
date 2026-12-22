function mp 
    playerctl -p cider play
    termdown $argv; playerctl -p cider pause
end
